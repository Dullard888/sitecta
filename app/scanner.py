from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import re
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from .config import settings
from .db import connect, finish_run, start_run, update_run, upsert_lead, should_skip, top_leads, create_batch, matches_list_rules, add_campaign_leads
from .extract import (
    extract_contacts, extract_title, extract_h1, extract_description, extract_company, extract_city,
    detect_niche, detect_niche_with_confidence, find_contact_pages, merge_contacts, extract_brand_assets, is_parking_or_stub,
    extract_city_with_confidence,
)
from .renderer import Renderer, RendererUnavailable
from .scoring import design_score, business_score, lead_score, make_pitch, contact_score, alive_score, money_score, composite_lead_score
from .pagespeed import enabled as pagespeed_enabled, inspect as pagespeed_inspect
from .vision import enabled as vision_enabled, score_screenshot
from .learning import train_and_apply
from .exporter import export_xlsx, export_csv
from .data_quality import data_quality_score
from .proxy_pool import ProxyPool
from .ai_qualification import enabled as qualification_enabled, qualify as ai_qualify
from .phone_validation import filter_phones

log = logging.getLogger(__name__)
DEFAULT_CONTACT_PATHS = ("/contacts", "/kontakty", "/contact", "/about", "/o-kompanii", "/rekvizity")
ProgressCB = Callable[[dict], Awaitable[None]]


def _normalize_domain_line(line: str) -> str | None:
    raw = line.strip().lower()
    if not raw or raw.startswith("#"):
        return None
    raw = re.sub(r"^https?://", "", raw).split("/", 1)[0].strip(".")
    raw = raw.split(":", 1)[0]
    targets = []
    for tld in settings.target_tlds:
        t = tld.lower().lstrip(".")
        try: t = t.encode("idna").decode("ascii")
        except Exception: pass
        targets.append(t)
    return raw if any(raw.endswith("." + t) for t in targets) else None


def iter_domains(path: Path):
    """Compatibility iterator from the beginning of a domain file."""
    seen = set()
    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            raw = _normalize_domain_line(line)
            if raw and raw not in seen:
                seen.add(raw)
                yield raw


def _cursor_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".cursor.json")


def _pool_fingerprint(path: Path, sample_bytes: int = 4_096) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        h.update(fh.read(sample_bytes))
    return h.hexdigest()


def _domain_before_offset(path: Path, offset: int) -> str | None:
    if offset <= 0:
        return None
    with path.open("rb") as fh:
        start = max(0, offset - 4096)
        fh.seek(start)
        chunk = fh.read(offset - start).rstrip(b"\r\n")
    if not chunk:
        return None
    line = chunk.splitlines()[-1].decode("utf-8", errors="ignore")
    return _normalize_domain_line(line)


def _load_cursor(path: Path) -> tuple[int, bool]:
    """Return byte offset and whether a saved cursor was successfully restored."""
    cursor_file = _cursor_path(path)
    if not cursor_file.exists():
        return 0, False
    try:
        data = json.loads(cursor_file.read_text(encoding="utf-8"))
        fingerprint_bytes = max(1, int(data.get("fingerprint_bytes", 4096) or 4096))
        if data.get("fingerprint") != _pool_fingerprint(path, fingerprint_bytes):
            return 0, False
        offset = max(0, int(data.get("offset", 0) or 0))
        size = path.stat().st_size
        if offset > size:
            return 0, False
        anchor = str(data.get("last_domain") or "").strip().lower()
        if offset and anchor and _domain_before_offset(path, offset) != anchor:
            return 0, False
        return offset, offset > 0
    except Exception:
        return 0, False


def _save_cursor(path: Path, offset: int, last_domain: str | None = None) -> None:
    cursor_file = _cursor_path(path)
    fingerprint_bytes = max(1, min(4096, path.stat().st_size))
    payload = {
        "offset": max(0, int(offset)),
        "last_domain": last_domain or "",
        "fingerprint_bytes": fingerprint_bytes,
        "fingerprint": _pool_fingerprint(path, fingerprint_bytes),
    }
    tmp = cursor_file.with_suffix(cursor_file.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(cursor_file)


def iter_domains_from_offset(path: Path, offset: int = 0):
    """Yield (domain, byte_offset_after_line), starting from a persistent byte cursor."""
    seen = set()
    with path.open("rb") as fh:
        size = path.stat().st_size
        if offset < 0 or offset > size:
            offset = 0
        fh.seek(offset)
        # Saved offsets are always exact line boundaries. If an external edit broke that
        # assumption, discard the partial line rather than producing a corrupted domain.
        if offset > 0:
            fh.seek(offset - 1)
            prev = fh.read(1)
            fh.seek(offset)
            if prev not in {b"\n", b"\r"}:
                fh.readline()
        while True:
            line = fh.readline()
            if not line:
                break
            next_offset = fh.tell()
            raw = _normalize_domain_line(line.decode("utf-8", errors="ignore"))
            if raw and raw not in seen:
                seen.add(raw)
                yield raw, next_offset


def _bootstrap_cursor_from_db(con, path: Path) -> tuple[int, str | None, int]:
    """Migrate pre-cursor installations by finding the already-scanned contiguous prefix."""
    offset = 0
    last_domain: str | None = None
    skipped = 0
    for domain, next_offset in iter_domains_from_offset(path, 0):
        if not settings.skip_already_scanned or not should_skip(con, domain, settings.rescan_after_days):
            break
        offset = next_offset
        last_domain = domain
        skipped += 1
    if offset > 0:
        _save_cursor(path, offset, last_domain)
    return offset, last_domain, skipped


async def _request(client: httpx.AsyncClient, url: str):
    try:
        return await client.get(url, follow_redirects=True)
    except Exception:
        return None


async def fetch_first(secure: httpx.AsyncClient, insecure: httpx.AsyncClient, domain: str):
    flags = {"tls_problem": False}
    https = f"https://{domain}/"
    r = await _request(secure, https)
    if r is not None and r.status_code < 400 and "html" in r.headers.get("content-type", "").lower():
        return r, flags

    r2 = await _request(insecure, https)
    if r2 is not None and r2.status_code < 400 and "html" in r2.headers.get("content-type", "").lower():
        flags["tls_problem"] = True
        return r2, flags

    r3 = await _request(secure, f"http://{domain}/")
    if r3 is not None and r3.status_code < 400 and "html" in r3.headers.get("content-type", "").lower():
        return r3, flags
    return None, flags


async def robots_allowed(client: httpx.AsyncClient, base_url: str) -> bool:
    p = urlparse(base_url)
    robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
    try:
        r = await client.get(robots_url, follow_redirects=True)
        if r.status_code >= 400:
            return True
        rp = RobotFileParser()
        rp.set_url(robots_url)
        rp.parse(r.text.splitlines())
        return rp.can_fetch(settings.user_agent, base_url)
    except Exception:
        return True


class StageBudget:
    def __init__(self, limit: int):
        self.limit = max(0, limit)
        self.used = 0
        self.lock = asyncio.Lock()

    async def take(self) -> bool:
        async with self.lock:
            if self.limit and self.used >= self.limit:
                return False
            self.used += 1
            return True


async def analyze_domain(
    domain: str,
    secure: httpx.AsyncClient,
    insecure: httpx.AsyncClient,
    renderer: Renderer | None,
    ps_budget: StageBudget,
    vision_budget: StageBudget,
    market: str = "",
    tlds: list[str] | None = None,
) -> dict:
    response, fetch_flags = await fetch_first(secure, insecure, domain)
    if response is None:
        return {"domain": domain, "error": "site unavailable", "lead_score": 0, "rank_score": 0, "features": {}}

    final_url = str(response.url)
    robots_client = insecure if fetch_flags.get("tls_problem") else secure
    if not await robots_allowed(robots_client, final_url):
        return {
            "domain": domain, "final_url": final_url, "http_status": response.status_code,
            "error": "robots.txt disallows crawl", "lead_score": 0, "rank_score": 0,
            "features": fetch_flags,
        }

    html = response.text[: settings.max_html_bytes]
    title = extract_title(html)
    if is_parking_or_stub(html, title):
        return {
            "domain": domain, "final_url": final_url, "title": title,
            "http_status": response.status_code, "error": "parking/stub page",
            "lead_score": 0, "rank_score": 0, "features": {**fetch_flags, "parking": True},
        }

    contacts = extract_contacts(html)
    contact_urls = find_contact_pages(final_url, html, settings.contact_pages_limit)
    p = urlparse(final_url)
    base = f"{p.scheme}://{p.netloc}"
    for path in DEFAULT_CONTACT_PATHS:
        url = base + path
        if url not in contact_urls:
            contact_urls.append(url)

    extra_html_parts: list[str] = []
    fetch_client = insecure if fetch_flags.get("tls_problem") else secure
    confirmed_contact_urls: list[str] = []
    for url in contact_urls[: settings.contact_pages_limit]:
        try:
            await asyncio.sleep(settings.per_host_delay)
            r = await fetch_client.get(url, follow_redirects=True)
            if r.status_code < 400 and "html" in r.headers.get("content-type", "").lower():
                extra = r.text[:1_000_000]
                if len(extra) > 100:
                    confirmed_contact_urls.append(str(r.url))
                    extra_html_parts.append(extra)
                    contacts = merge_contacts(contacts, extract_contacts(extra))
        except Exception:
            pass

    # Keep phone data aligned with the market implied by the domain.  This
    # removes common scrape false positives such as +700... on .ru sites before
    # contact scoring, deduplication and campaign filtering can treat them as a
    # real business phone.
    contacts["phones"] = filter_phones(contacts.get("phones", []), domain=domain, market=market, tlds=tlds)

    combined_html = html + "\n" + "\n".join(extra_html_parts)
    niche, niche_confidence, niche_evidence = detect_niche_with_confidence(combined_html)
    city, city_confidence, city_evidence = extract_city_with_confidence(combined_html)
    brand = extract_brand_assets(final_url, html)

    d_score, d_reasons, d_features = design_score(html, final_url)
    b_score, b_reasons, b_features = business_score(combined_html, contacts, confirmed_contact_urls)
    if fetch_flags.get("tls_problem"):
        d_score = min(100, d_score + 7)
        d_reasons.append("проблема с TLS/сертификатом")
        d_features["tls_problem"] = True
    preliminary = lead_score(d_score, b_score, bool(contacts.get("phones")))

    render_data: dict = {}
    if renderer and (d_score >= settings.render_threshold or b_score >= 52 or preliminary >= 42):
        try:
            render_data = await renderer.inspect(final_url, domain)
            d_score, d_reasons, d_features2 = design_score(html, final_url, render=render_data)
            d_features.update(d_features2)
            for key in ("mobile_layout_stable", "desktop_layout_stable", "render_layout_stable"):
                if key in render_data:
                    d_features[key] = render_data[key]
            if fetch_flags.get("tls_problem"):
                d_score = min(100, d_score + 7)
                if "проблема с TLS/сертификатом" not in d_reasons:
                    d_reasons.append("проблема с TLS/сертификатом")
        except Exception as exc:
            log.debug("render failed for %s: %r", domain, exc)

    ps_data: dict = {}
    current = lead_score(d_score, b_score, bool(contacts.get("phones")))
    if pagespeed_enabled() and current >= settings.pagespeed_threshold and await ps_budget.take():
        try:
            ps_data = await pagespeed_inspect(secure, final_url)
            d_score, d_reasons, d_features2 = design_score(html, final_url, render=render_data or None, pagespeed=ps_data)
            d_features.update(d_features2)
            if fetch_flags.get("tls_problem"):
                d_score = min(100, d_score + 7)
        except Exception as exc:
            log.debug("pagespeed failed for %s: %r", domain, exc)

    vision_data: dict = {}
    desktop_shot = render_data.get("desktop_screenshot_path")
    if desktop_shot and vision_enabled() and d_score >= settings.vision_threshold and await vision_budget.take():
        try:
            vision_data = await asyncio.to_thread(score_screenshot, desktop_shot, domain)
            if vision_data.get("visual_score") is not None:
                d_score = round(d_score * 0.68 + int(vision_data["visual_score"]) * 0.32)
                for problem in vision_data.get("vision_problems", []):
                    d_reasons.append("AI: " + problem)
        except Exception as exc:
            log.debug("vision failed for %s: %r", domain, exc)

    features = {**d_features, **b_features, **fetch_flags}
    features.update({"design_score": d_score, "business_score": b_score})
    c_score, c_reasons = contact_score(contacts, features)
    a_score, a_reasons = alive_score(combined_html, response.status_code, features)
    m_score, m_reasons = money_score(b_score, combined_html, features)
    total = composite_lead_score(d_score, m_score, c_score, a_score)
    features.update({
        "need_score": d_score, "money_score": m_score, "contact_score": c_score, "alive_score": a_score,
        "niche_confidence": niche_confidence, "niche_evidence": niche_evidence,
        "city_confidence": city_confidence, "city_evidence": city_evidence,
        "brand_logo_url": brand.get("logo_url", ""), "brand_og_image_url": brand.get("og_image_url", ""),
    })
    reasons = d_reasons + b_reasons + c_reasons + a_reasons + m_reasons
    pitch = make_pitch(reasons, niche, city, bool(contacts.get("phones")))
    quality_probe = {"phones": contacts.get("phones", []), "emails": contacts.get("emails", []), "company": extract_company(combined_html), "title": title, "city": city, "niche": niche}
    quality_score, quality_issues = data_quality_score(quality_probe)
    features["data_quality_score"] = quality_score
    reasons.extend("Данные: " + x for x in quality_issues)

    qualification = {}
    if qualification_enabled() and total >= settings.ai_qualification_threshold and await vision_budget.take():
        try:
            draft = {
                "domain": domain, "company": quality_probe.get("company"), "title": title, "niche": niche, "city": city,
                "need_score": d_score, "money_score": m_score, "contact_score": c_score, "alive_score": a_score,
                "phones": contacts.get("phones", []), "emails": contacts.get("emails", []), "reasons": reasons,
            }
            qualification = await asyncio.to_thread(ai_qualify, draft, desktop_shot)
            if qualification:
                features["ai_qualification"] = qualification
                qscore = int(qualification.get("qualification_score", total) or total)
                conf = int(qualification.get("qualification_confidence", 0) or 0)
                if conf >= 45:
                    total = round(total * 0.84 + qscore * 0.16)
                reasons.extend("AI квалификация: " + x for x in qualification.get("why_now", []))
                if qualification.get("call_angle"):
                    pitch = [str(qualification["call_angle"])] + list(pitch or [])
        except Exception as exc:
            log.debug("AI qualification failed for %s: %r", domain, exc)

    return {
        "domain": domain,
        "final_url": final_url,
        "title": title,
        "h1": extract_h1(html),
        "description": extract_description(html),
        "company": extract_company(combined_html),
        "city": city,
        "niche": niche,
        "design_score": d_score,
        "business_score": b_score,
        "need_score": d_score,
        "money_score": m_score,
        "contact_score": c_score,
        "alive_score": a_score,
        "lead_score": total,
        "rank_score": total,
        "visual_score": vision_data.get("visual_score"),
        "vision_problems": vision_data.get("vision_problems", []),
        "pagespeed_performance": ps_data.get("performance"),
        "pagespeed_accessibility": ps_data.get("accessibility"),
        "pagespeed_best_practices": ps_data.get("best_practices"),
        "pagespeed_seo": ps_data.get("seo"),
        **contacts,
        "contact_pages": confirmed_contact_urls,
        "reasons": reasons,
        "pitch": pitch,
        "features": {**features, **brand},
        "mobile_screenshot_path": render_data.get("mobile_screenshot_path"),
        "desktop_screenshot_path": desktop_shot,
        "http_status": response.status_code,
        "error": None,
    }


async def run_scan(
    input_path: str | Path | None = None,
    limit: int | None = None,
    *,
    force: bool = False,
    no_render: bool = False,
    progress_cb: ProgressCB | None = None,
    auto_batch: bool = True,
    cancel_event: asyncio.Event | None = None,
    campaign_id: int | None = None,
    user_id: str | None = None,
) -> dict:
    input_path = Path(input_path or settings.domain_pool_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Domain input not found: {input_path}")

    # Defense in depth for distributed commercial builds. The GUI/Telegram layer
    # already checks the license, but direct calls to run_scan must not become a
    # trivial bypass. Candidate chunks are server-issued and signed as well.
    from .build_flags import COMMERCIAL_BUILD
    if COMMERCIAL_BUILD:
        from .license_client import require_license
        from .cloud_pool import verify_cloud_pool_grant
        await require_license("scanner")
        if settings.pool_provider != "license_cloud":
            raise RuntimeError("Commercial build requires server-authoritative cloud pool")
        verify_cloud_pool_grant(input_path)

    con = connect()
    campaign_market = ""
    campaign_tlds: list[str] = []
    if campaign_id is not None:
        row = con.execute("SELECT filters_json FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()
        if row:
            try:
                cf = json.loads(row[0] or "{}")
                campaign_market = str(cf.get("market") or "")
                campaign_tlds = [str(x) for x in (cf.get("tlds") or [])]
            except Exception:
                pass
    overall_before = int(con.execute("SELECT COUNT(*) FROM leads").fetchone()[0])
    run_id = start_run(con, str(input_path), limit)
    pool_bytes = input_path.stat().st_size
    cursor_bootstrapped = 0
    if force:
        cursor_start, cursor_restored = 0, False
        bootstrap_last = None
    else:
        cursor_start, cursor_restored = _load_cursor(input_path)
        if not cursor_restored and overall_before > 0:
            cursor_start, bootstrap_last, cursor_bootstrapped = _bootstrap_cursor_from_db(con, input_path)
            cursor_restored = cursor_start > 0
        else:
            bootstrap_last = None

    # producer_cursor is how far the producer has READ/queued. safe_cursor is the
    # largest contiguous prefix that is either already skipped or fully processed.
    # On manual stop we persist ONLY safe_cursor so queued-but-not-started domains
    # are never lost.
    producer_cursor = cursor_start
    producer_last_domain: str | None = bootstrap_last if not force else None
    safe_cursor = cursor_start
    safe_last_domain: str | None = bootstrap_last if not force else None
    next_seq = 0
    next_safe_seq = 0
    completed: dict[int, tuple[int, str]] = {}
    ack_lock = asyncio.Lock()

    queue: asyncio.Queue[tuple[int, str, int] | None] = asyncio.Queue(
        maxsize=max(100, settings.concurrency * 8)
    )
    counters = {
        "queued": 0,
        "done": 0,
        "ok": 0,
        "failed": 0,
        "skipped": 0,
        "strong": 0,
        "cancelled_pending": 0,
    }
    requested = int(limit or 0)
    lock = asyncio.Lock()
    headers = {
        "User-Agent": settings.user_agent,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
    }
    timeout = httpx.Timeout(settings.request_timeout)
    limits = httpx.Limits(
        max_connections=settings.concurrency * 3,
        max_keepalive_connections=settings.concurrency * 2,
    )
    ps_budget = StageBudget(settings.pagespeed_max_per_run)
    vision_budget = StageBudget(max(settings.vision_max_per_run, settings.ai_qualification_max_per_run))

    def cancelled() -> bool:
        return bool(cancel_event and cancel_event.is_set())

    async def acknowledge(seq: int, next_offset: int, domain: str) -> None:
        nonlocal next_safe_seq, safe_cursor, safe_last_domain
        async with ack_lock:
            completed[seq] = (next_offset, domain)
            while next_safe_seq in completed:
                safe_cursor, safe_last_domain = completed.pop(next_safe_seq)
                next_safe_seq += 1

    async def emit(extra: dict | None = None):
        if progress_cb:
            payload = {
                "run_id": run_id,
                "requested": requested,
                **counters,
                "overall_before": overall_before,
                "overall_estimate": overall_before + counters["done"],
                "cursor_start_bytes": cursor_start,
                "cursor_current_bytes": producer_cursor,
                "cursor_safe_bytes": safe_cursor,
                "cursor_total_bytes": pool_bytes,
                "cursor_restored": cursor_restored,
                "cursor_bootstrapped": cursor_bootstrapped,
                "cancel_requested": cancelled(),
            }
            if extra:
                payload.update(extra)
            await progress_cb(payload)

    async def queue_put_with_cancel(item: tuple[int, str, int]) -> bool:
        while not cancelled():
            try:
                queue.put_nowait(item)
                return True
            except asyncio.QueueFull:
                await asyncio.sleep(0.08)
        return False

    async def producer():
        nonlocal producer_cursor, producer_last_domain, next_seq
        for domain, next_offset in iter_domains_from_offset(input_path, cursor_start):
            if cancelled():
                break
            if limit is not None and counters["queued"] >= limit:
                break

            seq = next_seq
            next_seq += 1
            producer_cursor = next_offset
            producer_last_domain = domain

            if not force and settings.skip_already_scanned and should_skip(
                con, domain, settings.rescan_after_days
            ):
                counters["skipped"] += 1
                await acknowledge(seq, next_offset, domain)
                continue

            if not await queue_put_with_cancel((seq, domain, next_offset)):
                break
            counters["queued"] += 1

        for _ in range(settings.concurrency):
            await queue.put(None)

    async def worker(secure, insecure, renderer):
        while True:
            item = await queue.get()
            if item is None:
                queue.task_done()
                break
            seq, domain, next_offset = item

            # Once stop was requested, items that had only been queued are deliberately
            # dropped. They are NOT acknowledged, so the persisted cursor stops before
            # them and they remain available for the next run.
            if cancelled():
                async with lock:
                    counters["cancelled_pending"] += 1
                queue.task_done()
                continue

            try:
                # Keep the base scanner call backward-compatible for tests/plugins
                # that wrap analyze_domain with the historical six-argument signature.
                # Market-aware phone filtering is only passed when a campaign actually
                # supplies market/TLD constraints.
                if campaign_market or campaign_tlds:
                    lead = await analyze_domain(
                        domain, secure, insecure, renderer, ps_budget, vision_budget,
                        market=campaign_market, tlds=campaign_tlds,
                    )
                else:
                    lead = await analyze_domain(
                        domain, secure, insecure, renderer, ps_budget, vision_budget
                    )
                if not lead.get("error"):
                    allowed, why = matches_list_rules(
                        con, domain=domain, niche=str(lead.get("niche") or ""), city=str(lead.get("city") or "")
                    )
                    if not allowed:
                        lead["error"] = "filtered: " + str(why or "list rule")
                        lead.setdefault("features", {})["filtered_by_list"] = True
                upsert_lead(con, lead, run_id=run_id)
                await acknowledge(seq, next_offset, domain)
                async with lock:
                    counters["done"] += 1
                    if lead.get("error"):
                        counters["failed"] += 1
                    else:
                        counters["ok"] += 1
                        if int(lead.get("rank_score", 0)) >= settings.batch_min_score:
                            counters["strong"] += 1
                    done = counters["done"]
                if done % 10 == 0 or done <= 3:
                    print(
                        f"[{done}/{counters['queued'] or '?'}] {domain} -> "
                        f"{lead.get('rank_score',0)} | ok={counters['ok']} fail={counters['failed']}"
                    )
                if done % 25 == 0:
                    update_run(
                        con,
                        run_id,
                        total=counters["done"],
                        ok=counters["ok"],
                        failed=counters["failed"],
                        skipped=counters["skipped"],
                        strong=counters["strong"],
                    )
                    await emit({"last_domain": domain, "phase": "scan_sites"})
            except Exception as exc:
                upsert_lead(
                    con,
                    {
                        "domain": domain,
                        "error": f"worker error: {type(exc).__name__}",
                        "features": {},
                    },
                    run_id=run_id,
                )
                await acknowledge(seq, next_offset, domain)
                async with lock:
                    counters["done"] += 1
                    counters["failed"] += 1
                log.exception("worker error: %s", domain)
            finally:
                queue.task_done()

    async def run_workers(client_pairs, renderer):
        # With several healthy proxies configured, workers are distributed across them.
        # This is intentionally per-worker rather than per-request so HTTP keep-alive
        # remains useful and a single website is not hit from many IPs in one analysis.
        workers = []
        for i in range(settings.concurrency):
            secure, insecure, _proxy = client_pairs[i % len(client_pairs)]
            workers.append(asyncio.create_task(worker(secure, insecure, renderer)))
        await producer()
        await queue.join()
        await asyncio.gather(*workers)

    try:
        proxy_pool = ProxyPool()
        proxies: list[str | None] = [None]
        if settings.proxy_urls:
            health = await proxy_pool.healthcheck()
            good = [p for p in settings.proxy_urls if health.get(p)]
            if good:
                proxies = good
                await emit({"phase": "proxy_ready", "proxy_count": len(good), "proxy_total": len(settings.proxy_urls)})
            else:
                log.warning("No configured proxy passed healthcheck; falling back to direct connection")
                await emit({"phase": "proxy_fallback", "proxy_count": 0, "proxy_total": len(settings.proxy_urls)})

        async with AsyncExitStack() as stack:
            client_pairs = []
            for proxy in proxies:
                secure = await stack.enter_async_context(httpx.AsyncClient(
                    headers=headers, timeout=timeout, limits=limits, verify=True, proxy=proxy
                ))
                insecure = await stack.enter_async_context(httpx.AsyncClient(
                    headers=headers, timeout=timeout, limits=limits, verify=False, proxy=proxy
                ))
                client_pairs.append((secure, insecure, proxy))

            if no_render:
                await emit({"phase": "scan_sites"})
                await run_workers(client_pairs, None)
            else:
                async def renderer_status(payload: dict):
                    await emit(payload)

                # If stop was requested before Chromium even starts, do not spend time
                # opening/installing the browser.
                if cancelled():
                    await emit({"phase": "stopping"})
                else:
                    try:
                        screenshot_dir = None
                        if campaign_id is not None:
                            try:
                                from .campaign_storage import campaign_subdir
                                screenshot_dir = campaign_subdir(con, int(campaign_id), "screenshots")
                            except Exception:
                                screenshot_dir = None
                        async with Renderer(status_cb=renderer_status, output_dir=screenshot_dir) as renderer:
                            await emit({"phase": "scan_sites"})
                            await run_workers(client_pairs, renderer)
                    except RendererUnavailable as exc:
                        log.warning(
                            "Chromium unavailable; continuing without browser rendering: %s",
                            exc,
                        )
                        await emit({
                            "phase": "browser_unavailable",
                            "browser_fallback": True,
                            "browser_error": str(exc)[-1200:],
                        })
                        if not cancelled():
                            await emit({"phase": "scan_sites", "browser_fallback": True})
                            await run_workers(client_pairs, None)

        was_cancelled = cancelled()
        update_run(
            con,
            run_id,
            total=counters["done"],
            ok=counters["ok"],
            failed=counters["failed"],
            skipped=counters["skipped"],
            strong=counters["strong"],
        )
        finish_run(con, run_id, "cancelled" if was_cancelled else "done")

        # Normal completion reaches the producer cursor. Manual stop persists only the
        # contiguous safe cursor. This is what makes stop/resume lossless.
        if not force:
            _save_cursor(input_path, safe_cursor, safe_last_domain)

        # Confirm the durably processed prefix to the authoritative cloud-pool
        # server. This is what turns a temporary lease into a global cooldown and
        # prevents the same site from being handed to another tester. ACK failure
        # does not destroy the local scan result; the server lease remains in force
        # until it expires and the warning is retained in logs for diagnostics.
        if settings.pool_provider == "license_cloud":
            try:
                from .cloud_pool import acknowledge_cloud_pool_progress
                await acknowledge_cloud_pool_progress(input_path, safe_cursor)
            except Exception as exc:
                log.warning("cloud pool acknowledgement failed: %r", exc)

        learning = train_and_apply(con)
        personalized_learning = train_and_apply(con, user_id=str(user_id)) if user_id is not None else None

        # Campaign membership is evaluated against EVERY successfully analysed site
        # from this run. It must never depend on batch_min_score, CRM status, whether
        # the lead was already shown, or Telegram batching. That separation is
        # critical: the campaign is the prospecting truth; a batch is only delivery.
        campaign_matched_count = 0
        campaign_rejected_count = 0
        campaign_evaluated_count = 0
        campaign_match_domains: set[str] | None = None
        if campaign_id is not None:
            from .campaigns import CampaignFilters, evaluate_row
            from .db import record_campaign_evaluations
            campaign = con.execute("SELECT * FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()
            if campaign:
                try:
                    cf = CampaignFilters.from_dict(json.loads(campaign["filters_json"] or "{}"))
                    run_rows = con.execute(
                        "SELECT rowid AS id,* FROM leads WHERE last_run_id=? AND error IS NULL ORDER BY rank_score DESC",
                        (int(run_id),),
                    ).fetchall()
                    evaluations = []
                    matched_rows = []
                    for r in run_rows:
                        ok, reason = evaluate_row(r, cf)
                        evaluations.append((r["domain"], ok, reason))
                        if ok:
                            matched_rows.append(r)
                    campaign_evaluated_count = len(evaluations)
                    campaign_matched_count, campaign_rejected_count = record_campaign_evaluations(
                        con, int(campaign_id), int(run_id), evaluations
                    )
                    add_campaign_leads(con, int(campaign_id), (r["domain"] for r in matched_rows))
                    campaign_match_domains = {str(r["domain"]) for r in matched_rows}
                except Exception as exc:
                    log.warning("campaign filter failed: %r", exc)

        # Delivery batch remains NEW + unseen so old leads do not resurface.
        rows = top_leads(
            con,
            max(100_000, requested or 0),
            settings.batch_min_score,
            status="new",
            run_id=run_id,
            dedupe=True,
            unseen_only=True,
        )
        if campaign_match_domains is not None:
            rows = [r for r in rows if str(r["domain"]) in campaign_match_domains]
        batch_id = None
        if auto_batch and rows:
            title = (
                f"Проход #{run_id} (остановлен): все новые лиды — {len(rows)}"
                if was_cancelled
                else f"Проход #{run_id}: все новые лиды — {len(rows)}"
            )
            batch_id = create_batch(
                con, rows, title, settings.batch_min_score, run_id
            )

        export_rows = top_leads(con, 100_000, 0, status="all", dedupe=False)
        export_xlsx(export_rows, settings.exports_dir / "leads_all.xlsx")
        export_csv(export_rows, settings.exports_dir / "leads_all.csv")
        if campaign_id is not None:
            try:
                from .campaign_storage import export_campaign_snapshot
                export_campaign_snapshot(con, int(campaign_id))
            except Exception as exc:
                log.warning("campaign export failed: %r", exc)

        result = {
            "run_id": run_id,
            "batch_id": batch_id,
            "batch_count": len(rows),
            **counters,
            "learning": learning,
            "personalized_learning": personalized_learning,
            "campaign_id": campaign_id,
            "campaign_evaluated_count": campaign_evaluated_count,
            "campaign_matched_count": campaign_matched_count,
            "campaign_rejected_count": campaign_rejected_count,
            "cancelled": was_cancelled,
            "overall_before": overall_before,
            "overall_after": overall_before + counters["done"],
            "cursor_start_bytes": cursor_start,
            "cursor_current_bytes": safe_cursor,
            "cursor_safe_bytes": safe_cursor,
            "cursor_producer_bytes": producer_cursor,
            "cursor_total_bytes": pool_bytes,
            "cursor_restored": cursor_restored,
            "cursor_bootstrapped": cursor_bootstrapped,
        }
        await emit({
            "finished": True,
            "phase": "cancelled" if was_cancelled else "complete",
            "batch_id": batch_id,
            "cancelled": was_cancelled,
            "cursor_current_bytes": safe_cursor,
        })
        return result
    except Exception:
        finish_run(con, run_id, "failed")
        raise
    finally:
        con.close()

def main():
    ap = argparse.ArgumentParser(description="Production multi-market business prospect scanner")
    ap.add_argument("--input", default=str(settings.domain_pool_file))
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-render", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=getattr(logging, settings.log_level, logging.INFO), format="%(asctime)s %(levelname)s %(message)s")
    result = asyncio.run(run_scan(args.input, args.limit, force=args.force, no_render=args.no_render))
    print("DONE", result)


if __name__ == "__main__":
    main()
