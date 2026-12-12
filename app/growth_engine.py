from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from audit.service import AuditService
from enrichment.service import EnrichmentService
from jobs.runner import JobRepository
from sources.base import DiscoveryQuery, LeadSource

from .config import settings
from .db import connect, finish_run, get_campaign, record_campaign_evaluations, start_run, update_run
from .campaigns import CampaignFilters, evaluate_row
from .opportunity import OpportunityScorer
from .scanner import run_scan


ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]


class GrowthEngine:
    """One orchestrator for discovery → enrichment → audit → opportunity score."""

    def __init__(self):
        self.enrichment = EnrichmentService()
        self.audit = AuditService()
        self.scorer = OpportunityScorer()
        self.jobs = JobRepository()

    async def run_campaign(
        self, campaign_id: int, query: DiscoveryQuery, sources: Iterable[LeadSource],
        *, progress_cb: ProgressCallback | None = None, scan_websites: bool = True, cancel_event=None,
    ) -> dict[str, Any]:
        job_id = self.jobs.create("campaign", str(campaign_id), {"query": query.__dict__})
        self.jobs.start(job_id)
        counters = {"discovered": 0, "created": 0, "merged": 0, "audited": 0, "analysis_skipped": 0, "failed": 0}
        domains: list[str] = []
        touched_domains: list[str] = []
        def cancelled():return bool(cancel_event is not None and cancel_event.is_set())

        async def emit(phase: str):
            total = max(1, query.limit)
            if phase not in {'complete','cancelled'}:
                self.jobs.progress(job_id, min(90, int(counters["discovered"] * 60 / total)))
            if progress_cb:
                await progress_cb({"phase": phase, "job_id": job_id, "campaign_id": campaign_id, **counters})

        try:
            available = [source for source in sources if source.is_available()]
            per_source = max(1, (query.limit + max(1, len(available)) - 1) // max(1, len(available)))
            for source in available:
                if cancelled():break
                source_query = replace(query, limit=min(per_source, query.limit - counters["discovered"]))
                async for candidate in source.discover(source_query):
                    if cancelled():break
                    result = self.enrichment.persist(candidate, campaign_id)
                    counters["discovered"] += 1
                    counters["created" if result.created else "merged"] += 1
                    touched_domains.append(result.domain)
                    if result.has_website:
                        domains.append(result.domain)
                    if counters["discovered"] <= 3 or counters["discovered"] % 10 == 0:
                        await emit("discovery")
                    if counters["discovered"] >= query.limit:
                        break
                if counters["discovered"] >= query.limit:
                    break

            if scan_websites and domains and not cancelled():
                jobs_dir = settings.data_dir / "jobs"
                jobs_dir.mkdir(parents=True, exist_ok=True)
                domain_file = jobs_dir / f"campaign_{campaign_id}_{job_id}.txt"
                domain_file.write_text("\n".join(dict.fromkeys(domains)) + "\n", encoding="utf-8")
                await emit("website_scan")
                await run_scan(
                    domain_file, len(domains), force=False, progress_cb=progress_cb,
                    campaign_id=int(campaign_id), user_id="desktop", cancel_event=cancel_event,
                )

            con = connect()
            try:
                # Analyse only businesses touched by this discovery pass. Older
                # campaign members remain in the campaign, but must not be
                # re-audited on every run merely because they are still there.
                lead_domains = list(dict.fromkeys(touched_domains))
            finally:
                con.close()
            for domain in lead_domains:
                if cancelled():break
                try:
                    con = connect()
                    try:
                        fresh = con.execute(
                            """SELECT 1
                               FROM leads l
                               JOIN audit_runs a ON a.lead_domain=l.domain
                               WHERE l.domain=? AND a.finished_at IS NOT NULL AND a.status NOT IN ('running','failed','error')
                                 AND a.finished_at >= COALESCE(l.scanned_at,'')
                               ORDER BY a.id DESC LIMIT 1""",
                            (domain,),
                        ).fetchone()
                    finally:
                        con.close()
                    if fresh:
                        counters["analysis_skipped"] += 1
                        continue
                    run_id, audit = self.audit.run(domain, campaign_id)
                    self.scorer.persist(domain, run_id, audit)
                    counters["audited"] += 1
                except Exception:
                    counters["failed"] += 1
                if counters["audited"] % 10 == 0:
                    await emit("analysis")
            con = connect()
            try:
                campaign = get_campaign(con, int(campaign_id))
                filters = CampaignFilters.from_dict(json.loads(campaign["filters_json"] or "{}") if campaign else {})
                run_id = start_run(con, "growth_engine", query.limit)
                evaluations = []
                for domain in lead_domains:
                    row = con.execute("SELECT * FROM leads WHERE domain=?", (domain,)).fetchone()
                    matched, reason = evaluate_row(row, filters) if row else (False, "лид не найден")
                    evaluations.append((domain, matched, reason))
                    con.execute("UPDATE leads SET last_run_id=? WHERE domain=?", (run_id, domain))
                    if not matched:
                        con.execute("DELETE FROM campaign_leads WHERE campaign_id=? AND domain=?", (int(campaign_id), domain))
                con.commit()
                matched_count, rejected_count = record_campaign_evaluations(con, int(campaign_id), run_id, evaluations)
                update_run(con, run_id, total=len(evaluations), ok=len(evaluations), failed=counters["failed"], strong=sum(1 for d,m,_ in evaluations if m))
                finish_run(con, run_id)
                if cancelled():con.execute("UPDATE scan_runs SET status='cancelled' WHERE id=?",(run_id,)); con.commit()
                try:
                    from .campaign_storage import export_campaign_snapshot
                    export_campaign_snapshot(con, int(campaign_id))
                except Exception:
                    pass
            finally:
                con.close()
            self.jobs.cancel(job_id) if cancelled() else self.jobs.complete(job_id)
            await emit('cancelled' if cancelled() else 'complete')
            return {"job_id": job_id, "run_id": run_id, "campaign_id": campaign_id,
                    "done": len(evaluations), "ok": len(evaluations), "strong": matched_count,
                    "campaign_matched_count": matched_count, "campaign_rejected_count": rejected_count,
                    "campaign_evaluated_count": len(evaluations), 'cancelled':cancelled(), **counters}
        except asyncio.CancelledError:
            self.jobs.cancel(job_id)
            raise
        except Exception as exc:
            self.jobs.fail(job_id, str(exc))
            if progress_cb:
                await progress_cb({"phase": "error", "job_id": job_id, "error": str(exc), **counters})
            raise
