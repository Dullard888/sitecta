from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import sys
import time
import threading
import urllib.request
import urllib.error
import ssl
from pathlib import Path
from typing import Callable

from .config import settings

ProgressCB = Callable[[dict], None]


class PoolNetworkError(RuntimeError):
    """Network failure while refreshing the optional local candidate cache."""


def _release_cache_path() -> Path:
    return settings.data_dir / "commoncrawl_release.json"


def _ssl_context() -> ssl.SSLContext:
    # urllib uses the platform trust store by default. On some Windows/Python
    # installations that store is incomplete, while httpx already ships certifi.
    # Prefer certifi when available, then fall back to the normal system context.
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _open_url(req: urllib.request.Request | str, *, timeout: float, attempts: int | None = None):
    attempts = max(1, int(attempts or settings.commoncrawl_retries))
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            kwargs = {"timeout": timeout}
            if url.lower().startswith("https://"):
                kwargs["context"] = _ssl_context()
            return urllib.request.urlopen(req, **kwargs)
        except Exception as exc:
            last = exc
            if attempt < attempts:
                time.sleep(min(2.0, 0.45 * (2 ** (attempt - 1))))
    raise PoolNetworkError(f"Не удалось открыть {url}: {type(last).__name__}: {last}") from last


def _cached_release() -> str | None:
    path = _release_cache_path()
    if not path.exists():
        return None
    try:
        value = str(json.loads(path.read_text(encoding="utf-8")).get("release") or "").strip()
        return value or None
    except Exception:
        return None


def _save_release_cache(release: str) -> None:
    if not release:
        return
    try:
        path = _release_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps({"release": release, "saved_at": int(time.time())}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass


def _rank_url_candidates(url: str) -> list[str]:
    urls = [url]
    prefix = "https://data.commoncrawl.org/"
    if url.startswith(prefix):
        # Same public Common Crawl S3 bucket through AWS' HTTPS endpoint. This is
        # useful when a local ISP/AV/TLS stack has trouble only with data.commoncrawl.org.
        alt = "https://commoncrawl.s3.amazonaws.com/" + url[len(prefix):]
        if alt not in urls:
            urls.append(alt)
    return urls


def _open_rank_stream(url: str):
    errors: list[str] = []
    for candidate in _rank_url_candidates(url):
        req = urllib.request.Request(candidate, headers={"User-Agent": settings.user_agent})
        try:
            return _open_url(req, timeout=settings.commoncrawl_stream_timeout), candidate
        except Exception as exc:
            errors.append(f"{candidate}: {exc}")
    raise PoolNetworkError("Не удалось подключиться к Common Crawl. " + " | ".join(errors[-2:]))


class _CountingReader:
    """Counts compressed bytes consumed by gzip without buffering the whole file."""

    def __init__(self, raw):
        self.raw = raw
        self.bytes_read = 0

    def read(self, size: int = -1):
        data = self.raw.read(size)
        if data:
            self.bytes_read += len(data)
        return data

    def __getattr__(self, name):
        return getattr(self.raw, name)


def unreversed_domain(value: str) -> str:
    return ".".join(reversed(value.split(".")))


def discover_latest_release() -> str:
    req = urllib.request.Request(settings.commoncrawl_graphinfo, headers={"User-Agent": settings.user_agent})
    try:
        with _open_url(req, timeout=settings.commoncrawl_connect_timeout) as resp:
            data = json.load(resp)
        if not data:
            raise RuntimeError("Common Crawl graphinfo.json returned no releases")
        release = str(data[0]["id"]).strip()
        _save_release_cache(release)
        return release
    except Exception:
        cached = _cached_release()
        if cached:
            return cached
        fallback = str(settings.commoncrawl_fallback_release or "").strip()
        if fallback:
            return fallback
        raise


def discover_latest_ranks_url() -> tuple[str, str]:
    release = discover_latest_release()
    url = (
        f"https://data.commoncrawl.org/projects/hyperlinkgraph/{release}/domain/"
        f"{release}-domain-ranks.txt.gz"
    )
    return release, url


def discover_latest_vertices_url() -> tuple[str, str]:
    """Legacy helper kept for compatibility/debugging."""
    release = discover_latest_release()
    url = (
        f"https://data.commoncrawl.org/projects/hyperlinkgraph/{release}/domain/"
        f"{release}-domain-vertices.txt.gz"
    )
    return release, url


def count_existing(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        return sum(1 for line in fh if line.strip() and not line.startswith("#"))


def normalize_tlds(tlds) -> tuple[str, ...]:
    result: list[str] = []
    for raw in tlds or ():
        tld = str(raw or "").strip().lower().lstrip(".")
        if not tld:
            continue
        try:
            tld = tld.encode("idna").decode("ascii")
        except Exception:
            pass
        if tld not in result:
            result.append(tld)
    return tuple(result)


def count_matching(path: Path, tlds=()) -> int:
    labels = normalize_tlds(tlds)
    if not path.exists():
        return 0
    if not labels:
        return count_existing(path)
    total = 0
    with path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            domain = line.strip().lower()
            if domain and not domain.startswith("#") and any(domain.endswith("." + tld) for tld in labels):
                total += 1
    return total


def filter_pool_for_tlds(source: Path, tlds=(), output: Path | None = None) -> Path:
    labels = normalize_tlds(tlds)
    if not labels:
        return source
    if output is None:
        output = settings.data_dir / ("pool_" + "_".join(sorted(labels)) + ".txt")
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_suffix(output.suffix + ".tmp")
    with source.open("r", encoding="utf-8", errors="ignore") as src, tmp.open("w", encoding="utf-8") as dst:
        for line in src:
            domain = line.strip().lower()
            if domain and any(domain.endswith("." + tld) for tld in labels):
                dst.write(domain + "\n")
    tmp.replace(output)
    return output


def target_tld_labels() -> tuple[str, ...]:
    labels = []
    for tld in settings.target_tlds:
        raw = tld.lower().lstrip(".")
        try:
            raw = raw.encode("idna").decode("ascii")
        except Exception:
            pass
        if raw:
            labels.append(raw)
    return tuple(dict.fromkeys(labels))


def domain_matches_target(domain: str) -> bool:
    return any(domain.lower().endswith("." + tld) for tld in target_tld_labels())


_BAD_PREFIXES = (
    "www", "mail", "smtp", "ftp", "ns1", "ns2", "cpanel", "webmail", "autodiscover",
)


def domain_name_quality(domain: str, n_hosts: int = 1) -> tuple[int, list[str]]:
    """Cheap pre-filter for lead-gen quality. Higher is more human/business-like."""
    domain = domain.lower().strip(".")
    label = domain
    for tld in target_tld_labels():
        suffix = "." + tld
        if label.endswith(suffix):
            label = label[:-len(suffix)]
            break
    reasons: list[str] = []
    score = 100

    if not label or "." in label:
        # Pay-level domain input should normally be one registrable label + target TLD.
        score -= 25
        reasons.append("nested")

    if len(label) < 3:
        score -= 45
        reasons.append("too_short")
    elif len(label) > 34:
        score -= 35
        reasons.append("too_long")
    elif len(label) > 26:
        score -= 15
        reasons.append("long")

    digits = sum(ch.isdigit() for ch in label)
    alnum = sum(ch.isalnum() for ch in label)
    digit_ratio = digits / max(1, alnum)
    if label.isdigit():
        score -= 100
        reasons.append("numeric")
    elif digit_ratio > 0.40:
        score -= 55
        reasons.append("many_digits")
    elif digit_ratio > 0.22:
        score -= 25
        reasons.append("digits")

    if re.search(r"\d{5,}", label):
        score -= 45
        reasons.append("long_digit_run")
    elif re.search(r"\d{4}", label):
        score -= 20
        reasons.append("digit_run")

    hyphens = label.count("-")
    if hyphens >= 4:
        score -= 50
        reasons.append("many_hyphens")
    elif hyphens == 3:
        score -= 30
        reasons.append("hyphens")
    elif hyphens == 2:
        score -= 8

    if label.startswith("-") or label.endswith("-"):
        score -= 50
        reasons.append("edge_hyphen")

    if label.startswith(_BAD_PREFIXES) and "-" not in label:
        score -= 10
        reasons.append("infra_like")

    # Huge host counts skew toward platforms/CDNs/hosting rather than an SMB sales lead.
    if n_hosts > settings.priority_max_hosts:
        score -= 60
        reasons.append("too_many_hosts")
    elif n_hosts > 200:
        score -= 22
        reasons.append("many_hosts")
    elif n_hosts > 60:
        score -= 8

    # Punycode is allowed: a Cyrillic brand can still be a very good business lead.
    if label.startswith("xn--"):
        score += 3

    return max(0, min(100, score)), reasons


def _priority_score(harmonic_rank: int, name_quality: int, n_hosts: int) -> float:
    """Score only for metadata/debugging; output remains in rank-stream order."""
    rank_component = max(0.0, 100.0 - 12.0 * math.log10(max(1, harmonic_rank) / 10_000 + 1))
    host_bonus = 3.0 if 1 <= n_hosts <= 20 else 0.0
    return round(0.62 * name_quality + 0.38 * rank_component + host_bonus, 2)


def _parse_rank_line(line: str) -> tuple[int, float, int, float, str, int] | None:
    parts = line.rstrip("\n").split("\t")
    if len(parts) < 5 or parts[0].startswith("#"):
        return None
    try:
        harmonic_rank = int(parts[0])
        harmonic_value = float(parts[1])
        pagerank_rank = int(parts[2])
        pagerank_value = float(parts[3])
        rev_domain = parts[4].strip().lower()
        n_hosts = int(parts[5]) if len(parts) > 5 and parts[5].strip() else 1
    except (TypeError, ValueError):
        return None
    return harmonic_rank, harmonic_value, pagerank_rank, pagerank_value, rev_domain, n_hosts


def extract_priority_pool(
    output: Path,
    limit: int | None = None,
    url: str | None = None,
    force: bool = False,
    progress_cb: ProgressCB | None = None,
    cancel_event: threading.Event | None = None,
) -> int:
    """Build a multi-TLD prospect pool from Common Crawl's rank-sorted domain file.

    The rank stream is global and not grouped by TLD. We keep only configured pay-level
    domains, skip the very top of the global web, and reject machine-like names so the
    scanner starts from human/business-looking candidates across supported markets.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    existing = count_existing(output)
    if limit and existing >= limit and not force:
        if progress_cb:
            progress_cb({
                "phase": "commoncrawl_done",
                "pool_found": existing,
                "pool_target": limit,
                "pool_cached": True,
                "pool_mode": "priority_ranked",
            })
        return existing

    release, latest_url = discover_latest_ranks_url() if not url else ("custom", url)
    url = url or latest_url
    tmp = output.with_suffix(output.suffix + ".part")
    meta_tmp = output.with_suffix(output.suffix + ".meta.jsonl.part")
    meta_path = output.with_suffix(output.suffix + ".meta.jsonl")

    count = 0
    rank_rows_seen = 0
    target_seen = 0
    rejected_name = 0
    rejected_rank = 0
    duplicates = 0
    seen_domains: set[str] = set()
    cancelled = False

    print(f"Common Crawl release: {release}")
    print(f"Priority ranks stream: {url}")

    if progress_cb:
        progress_cb({
            "phase": "commoncrawl_priority",
            "commoncrawl_release": release,
            "pool_found": 0,
            "pool_target": limit or 0,
            "read_bytes": 0,
            "total_bytes": 0,
            "pool_mode": "priority_ranked",
            "harmonic_rank": 0,
            "target_seen": 0,
            "rejected_name": 0,
        })

    resp, opened_url = _open_rank_stream(url)
    if opened_url != url:
        print(f"Priority ranks fallback stream: {opened_url}")
    with resp:
        try:
            total_bytes = int(resp.headers.get("Content-Length") or 0)
        except Exception:
            total_bytes = 0
        counted = _CountingReader(resp)
        last_report = 0.0
        last_bytes = 0
        last_rank = 0

        with gzip.GzipFile(fileobj=counted) as gz, tmp.open("w", encoding="utf-8") as out, meta_tmp.open("w", encoding="utf-8") as meta:
            for raw in gz:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                rank_rows_seen += 1
                parsed = _parse_rank_line(raw.decode("utf-8", errors="replace"))
                if not parsed:
                    continue
                harmonic_rank, harmonic_value, pagerank_rank, pagerank_value, rev_domain, n_hosts = parsed
                last_rank = harmonic_rank

                if settings.priority_min_harmonic_rank and harmonic_rank < settings.priority_min_harmonic_rank:
                    rejected_rank += 1
                    continue
                if settings.priority_max_harmonic_rank and harmonic_rank > settings.priority_max_harmonic_rank:
                    break

                first_label = rev_domain.split(".", 1)[0]
                if first_label not in target_tld_labels():
                    # Rank file is NOT grouped by TLD. Keep streaming.
                    pass
                else:
                    target_seen += 1
                    domain = unreversed_domain(rev_domain)
                    if not domain_matches_target(domain) or domain.count(".") != 1:
                        continue
                    if domain in seen_domains:
                        duplicates += 1
                        continue

                    quality, quality_reasons = domain_name_quality(domain, n_hosts)
                    if quality < settings.priority_min_name_quality:
                        rejected_name += 1
                    else:
                        seen_domains.add(domain)
                        out.write(domain + "\n")
                        meta.write(json.dumps({
                            "domain": domain,
                            "harmonic_rank": harmonic_rank,
                            "harmonic_value": harmonic_value,
                            "pagerank_rank": pagerank_rank,
                            "pagerank_value": pagerank_value,
                            "n_hosts": n_hosts,
                            "name_quality": quality,
                            "priority_score": _priority_score(harmonic_rank, quality, n_hosts),
                            "quality_flags": quality_reasons,
                        }, ensure_ascii=False) + "\n")
                        count += 1
                        if count % 5_000 == 0:
                            print(
                                f"saved {count:,} priority target domains; global HC rank={harmonic_rank:,}",
                                file=sys.stderr,
                            )
                        if limit and count >= limit:
                            break

                now = time.monotonic()
                if progress_cb and (now - last_report >= 1.0 or counted.bytes_read - last_bytes >= 8 * 1024 * 1024):
                    progress_cb({
                        "phase": "commoncrawl_priority",
                        "commoncrawl_release": release,
                        "pool_found": count,
                        "pool_target": limit or 0,
                        "read_bytes": counted.bytes_read,
                        "total_bytes": total_bytes,
                        "rank_rows_seen": rank_rows_seen,
                        "harmonic_rank": last_rank,
                        "target_seen": target_seen,
                        "rejected_name": rejected_name,
                        "rejected_rank": rejected_rank,
                        "pool_mode": "priority_ranked",
                    })
                    last_report = now
                    last_bytes = counted.bytes_read

        if progress_cb:
            progress_cb({
                "phase": "commoncrawl_cancelled" if cancelled else "commoncrawl_done",
                "commoncrawl_release": release,
                "pool_found": count,
                "pool_target": limit or count,
                "read_bytes": counted.bytes_read,
                "total_bytes": total_bytes,
                "rank_rows_seen": rank_rows_seen,
                "harmonic_rank": last_rank,
                "target_seen": target_seen,
                "rejected_name": rejected_name,
                "rejected_rank": rejected_rank,
                "duplicates": duplicates,
                "pool_cached": False,
                "pool_mode": "priority_ranked",
                "cancelled": cancelled,
            })

    # On manual cancellation never shrink a previously usable pool. If the partial
    # ranked stream already extended it, keep that extension; otherwise preserve the
    # old pool and discard the temporary files.
    if cancelled and existing > count:
        tmp.unlink(missing_ok=True)
        meta_tmp.unlink(missing_ok=True)
        return existing

    tmp.replace(output)
    meta_tmp.replace(meta_path)
    return count


def extract_ru_priority(
    output: Path,
    limit: int | None = None,
    url: str | None = None,
    force: bool = False,
    progress_cb: ProgressCB | None = None,
    cancel_event: threading.Event | None = None,
) -> int:
    """Legacy API alias kept for 3.0.x callers."""
    return extract_priority_pool(output, limit, url, force, progress_cb, cancel_event)


def extract_ru(
    output: Path,
    limit: int | None = None,
    url: str | None = None,
    force: bool = False,
    progress_cb: ProgressCB | None = None,
    cancel_event: threading.Event | None = None,
) -> int:
    """Compatibility alias: production source is now the priority-ranked pool."""
    return extract_priority_pool(output, limit, url, force, progress_cb, cancel_event)


def prepare_local_pool(
    amount: int,
    *,
    tlds=(),
    progress_cb: ProgressCB | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """Prepare the local developer/source pool without making a refresh mandatory.

    A scan should never fail only because Common Crawl is temporarily slow when a
    sufficiently large cached pool is already present.  Network refresh is attempted
    only when the requested market does not have enough cached candidates.
    """
    requested = max(1, int(amount or 1))
    path = settings.domain_pool_file
    existing = count_existing(path)
    matching = count_matching(path, tlds)
    target = max(settings.min_domain_pool_size, requested * 3)

    if matching >= requested:
        if progress_cb:
            progress_cb({
                "phase": "commoncrawl_done",
                "pool_found": matching,
                "pool_target": requested,
                "pool_cached": True,
                "pool_mode": "local_cache",
            })
        return {"path": path, "existing": existing, "matching": matching, "refreshed": False, "fallback": False}

    try:
        # If an old Russia-only pool is present but the campaign asks for another
        # market, rebuild the cache from the multi-TLD ranked stream. The original
        # file is not replaced until the new stream completes successfully.
        ensure_pool(
            target,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            force=bool(existing and matching < requested),
        )
    except Exception as exc:
        fallback_matching = count_matching(path, tlds)
        if fallback_matching > 0:
            if progress_cb:
                progress_cb({
                    "phase": "pool_cache_fallback",
                    "pool_found": fallback_matching,
                    "pool_target": requested,
                    "pool_cached": True,
                    "pool_mode": "local_cache_fallback",
                    "pool_warning": f"Обновление пула недоступно: {type(exc).__name__}: {exc}",
                })
            return {"path": path, "existing": existing, "matching": fallback_matching, "refreshed": False, "fallback": True}
        raise PoolNetworkError(
            "Не удалось подготовить домены для выбранного рынка и локального кэша нет. "
            "Проверь интернет/антивирус или переключись на серверный пул лицензии."
        ) from exc

    matching_after = count_matching(path, tlds)
    if matching_after <= 0:
        raise RuntimeError("В подготовленном пуле нет доменов для выбранных зон")
    return {"path": path, "existing": count_existing(path), "matching": matching_after, "refreshed": True, "fallback": False}


def ensure_pool(
    size: int | None = None,
    progress_cb: ProgressCB | None = None,
    cancel_event: threading.Event | None = None,
    force: bool = False,
) -> int:
    size = size or settings.default_domain_pool_size
    return extract_priority_pool(
        settings.domain_pool_file,
        limit=size,
        force=force,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Build priority lead pool from Common Crawl domain ranks")
    ap.add_argument("--limit", type=int, default=settings.default_domain_pool_size)
    ap.add_argument("--output", default=str(settings.domain_pool_file))
    ap.add_argument("--url", default=None)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    n = extract_priority_pool(Path(args.output), args.limit, args.url, args.force)
    print(f"Done: {n:,} priority domains -> {args.output}")


if __name__ == "__main__":
    main()
