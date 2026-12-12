from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from audit.service import AuditService
from demos.factory import DemoFactory
from jobs.runner import JobRepository
from outreach_engine.engine import ObjectionAssistant, OutreachEngine

from .db import connect, get_lead
from .campaign_storage import campaign_subdir
from .renderer import Renderer
from .opportunity import OpportunityScorer


def analyze_lead(domain_or_id: str | int, campaign_id: int | None = None) -> dict[str, Any]:
    audit_id, audit = AuditService().run(domain_or_id, campaign_id)
    score = OpportunityScorer().persist(domain_or_id, audit_id, audit)
    return {"audit_run_id": audit_id, "score": asdict(score), "gaps": [asdict(x) for x in audit.gaps]}


def growth_details(domain_or_id: str | int) -> dict[str, Any]:
    con = connect()
    try:
        lead = get_lead(con, domain_or_id)
        if not lead:
            return {}
        domain = str(lead["domain"])
        audit = con.execute("SELECT * FROM audit_runs WHERE lead_domain=? ORDER BY id DESC LIMIT 1", (domain,)).fetchone()
        audit_id = int(audit["id"]) if audit else None
        return {
            "audit": dict(audit) if audit else {},
            "findings": [dict(x) for x in con.execute("SELECT * FROM audit_findings WHERE audit_run_id=? ORDER BY id", (audit_id,)).fetchall()] if audit_id else [],
            "gaps": [dict(x) for x in con.execute("SELECT * FROM sales_gaps WHERE lead_domain=? AND audit_run_id=(SELECT MAX(id) FROM audit_runs WHERE lead_domain=sales_gaps.lead_domain AND status='completed') ORDER BY severity DESC,id DESC", (domain,)).fetchall()],
            "score": dict(con.execute("SELECT * FROM opportunity_scores WHERE lead_domain=? ORDER BY id DESC LIMIT 1", (domain,)).fetchone() or {}),
            "recommendations": [dict(x) for x in con.execute("SELECT * FROM recommendations WHERE lead_domain=? AND audit_run_id=(SELECT MAX(id) FROM audit_runs WHERE lead_domain=recommendations.lead_domain AND status='completed') ORDER BY priority DESC,id DESC", (domain,)).fetchall()],
            "demos": [dict(x) for x in con.execute("SELECT * FROM demos WHERE lead_domain=? ORDER BY id DESC", (domain,)).fetchall()],
            "outreach": [dict(x) for x in con.execute("SELECT * FROM outreach_messages WHERE lead_domain=? ORDER BY variant_score DESC,id DESC", (domain,)).fetchall()],
            "notes": [dict(x) for x in con.execute("SELECT * FROM notes WHERE lead_domain=? ORDER BY id DESC", (domain,)).fetchall()],
            "timeline": [dict(x) for x in con.execute("SELECT * FROM funnel_events WHERE lead_domain=? ORDER BY id DESC", (domain,)).fetchall()],
            "sources": [dict(x) for x in con.execute("SELECT * FROM lead_sources WHERE domain=? ORDER BY id DESC", (domain,)).fetchall()],
        }
    finally:
        con.close()


async def create_demo(domain_or_id: str | int, reason: str = '') -> dict[str, Any]:
    con = connect()
    try:
        row = get_lead(con, domain_or_id)
        if not row:
            raise ValueError("Лид не найден")
        lead = dict(row)
        domain = str(row["domain"])
        gaps = [dict(x) for x in con.execute("SELECT * FROM sales_gaps WHERE lead_domain=? AND audit_run_id=(SELECT MAX(id) FROM audit_runs WHERE lead_domain=sales_gaps.lead_domain AND status='completed') ORDER BY severity DESC", (domain,)).fetchall()]
        recommendations = [dict(x) for x in con.execute("SELECT * FROM recommendations WHERE lead_domain=? AND audit_run_id=(SELECT MAX(id) FROM audit_runs WHERE lead_domain=recommendations.lead_domain AND status='completed') ORDER BY priority DESC", (domain,)).fetchall()]
        campaign_row = con.execute("SELECT campaign_id FROM campaign_leads WHERE domain=? ORDER BY added_at DESC,campaign_id DESC LIMIT 1", (domain,)).fetchone()
        demo_root = campaign_subdir(con, int(campaign_row[0]), "demos") if campaign_row else None
    finally:
        con.close()
    from datetime import datetime, timezone
    from uuid import uuid4
    from .config import settings
    version_dir=(demo_root or settings.concepts_dir) / 'versions' / (datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')+'_'+uuid4().hex[:6])
    factory = DemoFactory(root=version_dir)
    artifact = factory.build(lead, gaps=gaps, recommendations=recommendations,revision=reason)
    (artifact.output_dir/'revision.json').write_text(json.dumps({'reason':reason.strip() or 'Первая версия по сохранённым фактам','design_seed':artifact.design_seed},ensure_ascii=False,indent=2),encoding='utf-8')
    artifact = await factory.render_preview(artifact)
    con = connect()
    try:
        cur = con.execute(
            """INSERT INTO demos(lead_domain,design_seed,archetype,output_dir,index_path,preview_path,zip_path,facts_json)
               VALUES(?,?,?,?,?,?,?,?)""",
            (domain, artifact.design_seed, artifact.archetype, str(artifact.output_dir), str(artifact.index_path),
             str(artifact.preview_path or ""), str(artifact.zip_path or ""), json.dumps(artifact.facts, ensure_ascii=False)),
        )
        con.execute("UPDATE leads SET concept_path=? WHERE domain=?", (str(artifact.preview_path or artifact.index_path), domain))
        # A new visual must never move an active or completed deal backwards.
        from .ui_service import normalize_status
        if normalize_status(str(lead.get('status') or 'NEW')) in {'NEW','ANALYZED','FIT','HOT','DEMO_CREATED'}:
            con.execute("UPDATE leads SET status='DEMO_CREATED' WHERE domain=?", (domain,))
            con.execute("INSERT INTO funnel_events(lead_domain,from_status,to_status,actor) VALUES(?,?,?,'desktop')",
                        (domain, str(lead.get("status") or "ANALYZED"), "DEMO_CREATED"))
        con.commit()
        return {"id": int(cur.lastrowid), "index_path": str(artifact.index_path), "preview_path": str(artifact.preview_path or ""),
                "zip_path": str(artifact.zip_path or ""), "archetype": artifact.archetype}
    finally:
        con.close()


async def capture_screenshots(domain_or_id: str | int) -> dict[str, Any]:
    """Capture fresh mobile + desktop evidence for a lead.

    Campaigns with a user-selected result directory keep their screenshots under
    that directory.  The global screenshot folder remains the fallback for older
    leads that are not attached to a campaign.
    """
    from .config import settings
    if settings.investor_demo:
        raise ValueError('В демонстрационном режиме внешние сайты не открываются. Используйте локальное демо.')
    con = connect()
    try:
        row = get_lead(con, domain_or_id)
        if not row:
            raise ValueError("Лид не найден")
        lead = dict(row)
        domain = str(row["domain"])
        url = str(row["final_url"] or "").strip()
        if not url:
            raise ValueError("У лида нет доступного URL для скриншота")
        campaign_row = con.execute(
            "SELECT campaign_id FROM campaign_leads WHERE domain=? ORDER BY added_at DESC,campaign_id DESC LIMIT 1",
            (domain,),
        ).fetchone()
        shot_dir = campaign_subdir(con, int(campaign_row[0]), "screenshots") if campaign_row else None
    finally:
        con.close()

    async with Renderer(output_dir=shot_dir) as renderer:
        metrics = await renderer.inspect(url, domain)

    con = connect()
    try:
        current = get_lead(con, domain)
        try:
            features = json.loads(current["features_json"] or "{}") if current else {}
        except Exception:
            features = {}
        for key in (
            "horizontal_overflow", "tiny_text_ratio", "viewport_fit_ratio",
            "rendered_url", "mobile_layout_stable", "desktop_layout_stable", "render_layout_stable",
        ):
            if key in metrics:
                features[key] = metrics[key]
        con.execute(
            """UPDATE leads SET mobile_screenshot_path=?,desktop_screenshot_path=?,features_json=? WHERE domain=?""",
            (str(metrics.get("mobile_screenshot_path") or ""), str(metrics.get("desktop_screenshot_path") or ""),
             json.dumps(features, ensure_ascii=False), domain),
        )
        con.commit()
    finally:
        con.close()
    return {
        "mobile": str(metrics.get("mobile_screenshot_path") or ""),
        "desktop": str(metrics.get("desktop_screenshot_path") or ""),
        "stable": bool(metrics.get("render_layout_stable")),
        "mobile_stable": bool(metrics.get("mobile_layout_stable")),
        "desktop_stable": bool(metrics.get("desktop_layout_stable")),
    }


def generate_outreach(domain_or_id: str | int, channel: str, count: int = 3) -> list[dict[str, Any]]:
    con = connect()
    try:
        row = get_lead(con, domain_or_id)
        if not row:
            raise ValueError("Лид не найден")
        domain = str(row["domain"])
        gaps = [dict(x) for x in con.execute("SELECT * FROM sales_gaps WHERE lead_domain=? AND audit_run_id=(SELECT MAX(id) FROM audit_runs WHERE lead_domain=sales_gaps.lead_domain AND status='completed') ORDER BY severity DESC", (domain,)).fetchall()]
        lead = dict(row)
    finally:
        con.close()
    engine = OutreachEngine()
    drafts = engine.generate(lead, gaps=gaps, channel=channel, count=count)
    engine.persist(domain, drafts)
    con = connect()
    try:
        con.execute("UPDATE leads SET status='READY_TO_CONTACT' WHERE domain=? AND status IN ('FIT','HOT','DEMO_CREATED','ANALYZED')", (domain,))
        con.commit()
    finally:
        con.close()
    return [asdict(x) for x in drafts]


def add_note(domain_or_id: str | int, body: str, author: str = "desktop") -> int:
    con = connect()
    try:
        row = get_lead(con, domain_or_id)
        if not row:
            raise ValueError("Лид не найден")
        cur = con.execute("INSERT INTO notes(lead_domain,author,body) VALUES(?,?,?)", (row["domain"], author, body.strip()))
        con.commit()
        return int(cur.lastrowid)
    finally:
        con.close()


def demos_payload(limit: int = 300) -> list[dict[str, Any]]:
    con = connect()
    try:
        return [dict(x) for x in con.execute(
            """SELECT d.*,l.company,l.title,l.opportunity_score FROM demos d
               JOIN leads l ON l.domain=d.lead_domain ORDER BY d.id DESC LIMIT ?""", (int(limit),)
        ).fetchall()]
    finally:
        con.close()


def jobs_payload(limit: int = 300) -> list[dict[str, Any]]:
    return JobRepository().list_recent(limit)
