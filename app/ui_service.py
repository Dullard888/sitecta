from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import settings
from .db import (
    connect,
    analytics_summary,
    list_campaigns as db_list_campaigns,
    get_campaign,
    create_campaign,
    update_campaign,
    delete_campaign,
    campaign_leads,
    campaign_evaluation_rows,
    campaign_evaluation_count,
    campaign_latest_run_id,
    get_lead,
    set_crm_status,
    set_note,
    set_deal_amount,
    assign_lead,
    list_team,
    add_reminder,
    due_reminders,
    json_value,
)
from .exporter import export_xlsx, export_csv

STATUS_LABELS = {
    "NEW": "Новый", "ENRICHING": "Обогащение", "ANALYZED": "Проанализирован",
    "REJECTED": "Не подходит", "FIT": "Подходит", "HOT": "Горячий",
    "DEMO_CREATED": "Демо создано", "READY_TO_CONTACT": "Готов к контакту",
    "CONTACTED": "Связались", "REPLIED": "Ответил", "INTERESTED": "Заинтересован",
    "CALL_SCHEDULED": "Созвон назначен", "PROPOSAL_SENT": "Предложение отправлено",
    "WON": "Сделка выиграна", "LOST": "Сделка проиграна", "DO_NOT_CONTACT": "Не связываться",
}

STATUS_COLORS = {
    "NEW": "#8491A6", "ENRICHING": "#7C8CFF", "ANALYZED": "#5EA8FF",
    "REJECTED": "#8B6670", "FIT": "#9B8AFB", "HOT": "#F2B84B",
    "DEMO_CREATED": "#C084FC", "READY_TO_CONTACT": "#45B8A6", "CONTACTED": "#3BB8D4",
    "REPLIED": "#4CC9A4", "INTERESTED": "#69D18F", "CALL_SCHEDULED": "#7BD389",
    "PROPOSAL_SENT": "#A3D65C", "WON": "#43D39A", "LOST": "#C26A74", "DO_NOT_CONTACT": "#6F7888",
}

LEGACY_STATUS_MAP = {
    "new": "NEW", "selected": "FIT", "work": "ANALYZED",
    "called": "CONTACTED", "no_answer": "CONTACTED", "callback": "REPLIED",
    "interested": "INTERESTED", "proposal": "PROPOSAL_SENT",
    "negotiation": "PROPOSAL_SENT", "sold": "WON", "rejected": "LOST",
    "junk": "REJECTED",
}

SUCCESSFUL_VIEW = "successful"
HOT_VIEW = "hot"
LAST_RUN_VIEW = "last_run"


def _rows_to_dicts(rows) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


def normalize_status(value: str | None) -> str:
    raw = str(value or "NEW").strip()
    if raw in STATUS_LABELS:
        return raw
    return LEGACY_STATUS_MAP.get(raw.casefold(), raw.upper() if raw.upper() in STATUS_LABELS else "NEW")


def status_db_values(value: str | None) -> tuple[str, ...]:
    """All DB spellings that represent one visible CRM stage.

    Sitecta has historical lowercase statuses and newer uppercase CRM stages in
    real customer databases.  The UI must treat them as one stage rather than
    forcing a risky destructive migration of existing rows.
    """
    normalized = normalize_status(value)
    values = [normalized]
    values.extend(old for old, new in LEGACY_STATUS_MAP.items() if new == normalized)
    # Preserve order while removing duplicates.
    return tuple(dict.fromkeys(values))


def _one(sql: str, params: tuple[Any, ...] = ()) -> int:
    con = connect()
    try:
        row = con.execute(sql, params).fetchone()
        return int(row[0] or 0) if row else 0
    finally:
        con.close()


def dashboard_payload() -> dict[str, Any]:
    con = connect()
    try:
        a = analytics_summary(con)
        a["new"] = int(con.execute("SELECT COUNT(*) FROM leads WHERE status IN ('NEW','new') AND error IS NULL").fetchone()[0])
        a["work"] = int(con.execute("SELECT COUNT(*) FROM leads WHERE status IN ('FIT','HOT','ANALYZED','selected','work') AND error IS NULL").fetchone()[0])
        a["successful"] = int(con.execute(
            """SELECT COUNT(*) FROM leads
               WHERE error IS NULL AND duplicate_of IS NULL
                 AND (COALESCE(rank_score,0)>0 OR COALESCE(lead_score,0)>0)"""
        ).fetchone()[0])
        a["hot"] = int(con.execute("SELECT COUNT(*) FROM leads WHERE error IS NULL AND duplicate_of IS NULL AND (opportunity_score>=75 OR (opportunity_confidence=0 AND rank_score>=70))").fetchone()[0])
        a["analyzed"] = int(con.execute("SELECT COUNT(*) FROM leads WHERE opportunity_confidence>0").fetchone()[0])
        a["demos"] = int(con.execute("SELECT COUNT(DISTINCT lead_domain) FROM demos").fetchone()[0])
        a["ready"] = int(con.execute("SELECT COUNT(*) FROM leads WHERE status='READY_TO_CONTACT'").fetchone()[0])
        a["replies"] = int(con.execute("SELECT COUNT(*) FROM leads WHERE status IN ('REPLIED','INTERESTED','CALL_SCHEDULED','PROPOSAL_SENT','WON')").fetchone()[0])
        a["recent"] = _rows_to_dicts(con.execute(
            """SELECT rowid AS id,* FROM leads
               WHERE error IS NULL AND duplicate_of IS NULL
                 AND (COALESCE(rank_score,0)>0 OR COALESCE(lead_score,0)>0)
               ORDER BY scanned_at DESC,rank_score DESC LIMIT 8"""
        ).fetchall())
        a["latest_run"] = dict(con.execute(
            "SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1"
        ).fetchone() or {})
        return a
    finally:
        con.close()


def lead_counts() -> dict[str, int]:
    con = connect()
    try:
        counts = {
            "all": int(con.execute("SELECT COUNT(*) FROM leads").fetchone()[0]),
            "successful": int(con.execute(
                """SELECT COUNT(*) FROM leads
                   WHERE error IS NULL AND duplicate_of IS NULL
                     AND (COALESCE(rank_score,0)>0 OR COALESCE(lead_score,0)>0)"""
            ).fetchone()[0]),
            "hot": int(con.execute("SELECT COUNT(*) FROM leads WHERE error IS NULL AND duplicate_of IS NULL AND (opportunity_score>=75 OR (opportunity_confidence=0 AND rank_score>=70))").fetchone()[0]),
        }
        for st in STATUS_LABELS:
            variants = status_db_values(st)
            placeholders = ",".join("?" for _ in variants)
            counts[st] = int(con.execute(
                f"SELECT COUNT(*) FROM leads WHERE error IS NULL AND status IN ({placeholders})",
                variants,
            ).fetchone()[0])
        return counts
    finally:
        con.close()


def latest_run_id() -> int | None:
    con = connect()
    try:
        r = con.execute("SELECT id FROM scan_runs ORDER BY id DESC LIMIT 1").fetchone()
        return int(r[0]) if r else None
    finally:
        con.close()


def list_leads(
    *,
    view: str = "successful",
    query: str = "",
    status: str = "all",
    min_score: int = 0,
    niche: str = "",
    city: str = "",
    has_phone: bool | None = None,
    limit: int = 300,
    offset: int = 0,
    run_id: int | None = None,
    campaign_id: int | None = None,
    campaign_mode: str = "matched",
    source: str = "",
    website_presence: str = "all",
    gap: str = "",
    sort: str = 'priority',
) -> tuple[list[dict[str, Any]], int]:
    con = connect()
    try:
        # Campaign-scoped lead views are intentionally separate from the global
        # database. "matched" means all successful prospects that passed campaign
        # filters; "rejected" is an audit view; "evaluated" shows both.
        if campaign_id is not None:
            cid=int(campaign_id); rid=run_id
            if campaign_mode in {'last_matched','last_rejected','last_evaluated'} and rid is None:
                rid=campaign_latest_run_id(con,cid)
                if rid is None:return [],0
            where=['ce.campaign_id=?']; params=[cid]
            if rid is not None:where.append('ce.run_id=?'); params.append(int(rid))
            else:where.append('ce.run_id=(SELECT MAX(e.run_id) FROM campaign_evaluations e WHERE e.campaign_id=ce.campaign_id AND e.domain=ce.domain)')
            if campaign_mode in {'matched','last_matched','hot'}:where.append('ce.matched=1')
            elif campaign_mode in {'rejected','last_rejected'}:where.append('ce.matched=0')
            priority='CASE WHEN l.opportunity_confidence>0 THEN l.opportunity_score ELSE l.rank_score END'
            if campaign_mode=='hot':where.append('(l.opportunity_score>=75 OR (l.opportunity_confidence=0 AND l.rank_score>=70))')
            if status!='all':
                values=status_db_values(status); where.append('l.status IN ('+','.join('?' for _ in values)+')'); params.extend(values)
            if query.strip():
                where.append("(l.domain LIKE ? OR l.company LIKE ? OR l.title LIKE ? OR l.phones_json LIKE ? OR l.emails_json LIKE ?)"); params.extend(['%'+query.strip()+'%']*5)
            for column,value in [('niche',niche),('city',city),('source_summary',source),('strongest_gap',gap)]:
                if value.strip():where.append('l.'+column+' LIKE ?'); params.append('%'+value.strip()+'%')
            if min_score>0:where.append(priority+'>=?'); params.append(int(min_score))
            if has_phone is True:where.append("l.phones_json NOT IN ('[]','')")
            elif has_phone is False:where.append("l.phones_json IN ('[]','')")
            if website_presence in {'has_website','no_website'}:where.append('l.website_status=?'); params.append(website_presence)
            join=' FROM campaign_evaluations ce JOIN leads l ON l.domain=ce.domain WHERE '+' AND '.join(where)
            total=int(con.execute('SELECT COUNT(*)'+join,params).fetchone()[0])
            order={'company':"COALESCE(NULLIF(l.company,''),l.domain) COLLATE NOCASE,l.domain",
                   'recent':'l.scanned_at DESC,l.domain','next':"l.next_contact_at IS NULL OR l.next_contact_at='',l.next_contact_at,l.domain"}.get(sort,priority+' DESC,l.scanned_at DESC,l.domain')
            rows=con.execute('SELECT l.rowid AS id,l.*,ce.matched AS campaign_matched,ce.reason AS campaign_reason,ce.run_id AS campaign_run_id'+join+' ORDER BY '+order+' LIMIT ? OFFSET ?',params+[max(1,int(limit)),max(0,int(offset))]).fetchall()
            return [dict(r) for r in rows],total

        where: list[str] = []
        params: list[Any] = []

        if view in {SUCCESSFUL_VIEW, HOT_VIEW, LAST_RUN_VIEW} or status != "all":
            where.append("error IS NULL")
        if view == SUCCESSFUL_VIEW:
            where.append("duplicate_of IS NULL")
            # "Successful" is the audit list of valid positive-score scans.
            # The stricter commercial threshold belongs to the separate Hot view.
            where.append("(COALESCE(rank_score,0)>0 OR COALESCE(lead_score,0)>0)")
        elif view == HOT_VIEW:
            where.append("duplicate_of IS NULL")
            where.append("(opportunity_score>=75 OR (opportunity_confidence=0 AND rank_score>=70))")
        if min_score > 0:
            where.append("CASE WHEN opportunity_confidence>0 THEN opportunity_score ELSE rank_score END>=?")
            params.append(int(min_score))
        if view == LAST_RUN_VIEW:
            rid = run_id or latest_run_id()
            if rid is None:
                return [], 0
            where.append("last_run_id=?")
            params.append(int(rid))
        if status != "all":
            variants = status_db_values(status)
            where.append("status IN (%s)" % ",".join("?" for _ in variants))
            params.extend(variants)
        if query.strip():
            q = f"%{query.strip()}%"
            where.append("(domain LIKE ? OR title LIKE ? OR company LIKE ? OR phones_json LIKE ? OR emails_json LIKE ?)")
            params.extend([q, q, q, q, q])
        if niche.strip():
            where.append("niche LIKE ?")
            params.append(f"%{niche.strip()}%")
        if city.strip():
            where.append("city LIKE ?")
            params.append(f"%{city.strip()}%")
        if source.strip():
            where.append("source_summary LIKE ?")
            params.append(f"%{source.strip()}%")
        if website_presence in {"has_website", "no_website"}:
            where.append("website_status=?")
            params.append(website_presence)
        if gap.strip():
            where.append("strongest_gap LIKE ?")
            params.append(f"%{gap.strip()}%")
        if has_phone is True:
            where.append("phones_json NOT IN ('[]','')")
        elif has_phone is False:
            where.append("phones_json IN ('[]','')")

        where_sql = " AND ".join(where) if where else "1=1"
        total = int(con.execute(f"SELECT COUNT(*) FROM leads WHERE {where_sql}", tuple(params)).fetchone()[0])
        order={'company':"COALESCE(NULLIF(company,''),domain) COLLATE NOCASE,domain",
               'recent':'scanned_at DESC,domain', 'next':"next_contact_at IS NULL OR next_contact_at='',next_contact_at,domain"}.get(sort,
               'CASE WHEN opportunity_confidence>0 THEN opportunity_score ELSE rank_score END DESC,scanned_at DESC,domain')
        rows = con.execute(
            f"""SELECT rowid AS id,* FROM leads WHERE {where_sql}
                ORDER BY CASE WHEN error IS NULL THEN 0 ELSE 1 END,
                         {order}
                LIMIT ? OFFSET ?""",
            tuple(params + [int(limit), int(offset)]),
        ).fetchall()
        return _rows_to_dicts(rows), total
    finally:
        con.close()


def successful_for_run(run_id: int, limit: int = 100000) -> list[dict[str, Any]]:
    con = connect()
    try:
        return _rows_to_dicts(con.execute(
            """SELECT rowid AS id,* FROM leads
               WHERE error IS NULL AND duplicate_of IS NULL
                 AND (COALESCE(rank_score,0)>0 OR COALESCE(lead_score,0)>0)
                 AND last_run_id=?
               ORDER BY rank_score DESC,lead_score DESC LIMIT ?""",
            (int(run_id), int(limit)),
        ).fetchall())
    finally:
        con.close()


def run_summary(run_id: int) -> dict[str, Any]:
    con = connect()
    try:
        run = dict(con.execute("SELECT * FROM scan_runs WHERE id=?", (int(run_id),)).fetchone() or {})
        run["successful_count"] = int(con.execute(
            """SELECT COUNT(*) FROM leads
               WHERE last_run_id=? AND error IS NULL AND duplicate_of IS NULL
                 AND (COALESCE(rank_score,0)>0 OR COALESCE(lead_score,0)>0)""",
            (int(run_id),),
        ).fetchone()[0])
        run["hot_count"] = int(con.execute(
            "SELECT COUNT(*) FROM leads WHERE last_run_id=? AND error IS NULL AND (opportunity_score>=75 OR (opportunity_confidence=0 AND rank_score>=70))", (int(run_id),)
        ).fetchone()[0])
        return run
    finally:
        con.close()


def lead_details(domain_or_id: str | int) -> dict[str, Any] | None:
    con = connect()
    try:
        row = get_lead(con, domain_or_id)
        if not row:
            return None
        d = dict(row)
        for field in (
            "phones_json", "emails_json", "telegram_json", "vk_json", "max_json",
            "reasons_json", "features_json", "pitch_json", "vision_notes_json",
        ):
            try:
                d[field.removesuffix("_json")] = json.loads(d.get(field) or "[]" if field != "features_json" else d.get(field) or "{}")
            except Exception:
                d[field.removesuffix("_json")] = {} if field == "features_json" else []
        return d
    finally:
        con.close()


_UNCHANGED = object()

def save_lead_crm(
    lead_id: int,
    *,
    status: str,
    note: str | None = None,
    deal_amount: float | None = None,
    assigned_to: str | None | object = _UNCHANGED,
    next_contact_at: str | None | object = _UNCHANGED,
    user_id: str | None = "desktop",
) -> dict[str, Any] | None:
    con = connect()
    try:
        status = normalize_status(status)
        row = set_crm_status(con, lead_id, status, user_id=user_id, note=note or None, deal_amount=deal_amount)
        if row is None:
            return None
        if note is not None:
            set_note(con, lead_id, note)
        if deal_amount is not None:
            set_deal_amount(con, lead_id, deal_amount, user_id=user_id)
        if assigned_to is not _UNCHANGED:assign_lead(con, lead_id, assigned_to or None)
        if next_contact_at is not _UNCHANGED:
            con.execute("UPDATE reminders SET status='cancelled' WHERE domain=? AND status='pending'",(row['domain'],))
            con.execute('UPDATE leads SET next_contact_at=NULL WHERE domain=?',(row['domain'],)); con.commit()
            if next_contact_at and status not in {'WON','LOST','REJECTED','DO_NOT_CONTACT'}:
                add_reminder(con, lead_id, str(next_contact_at), text='Следующий контакт', user_id=user_id)
        return dict(get_lead(con, lead_id) or {})
    finally:
        con.close()


def team_members() -> list[dict[str, Any]]:
    con = connect()
    try:
        return _rows_to_dicts(list_team(con))
    finally:
        con.close()


def campaigns_payload() -> list[dict[str, Any]]:
    con = connect()
    try:
        out: list[dict[str, Any]] = []
        for row in db_list_campaigns(con):
            d = dict(row)
            d["lead_count"] = int(con.execute("SELECT COUNT(*) FROM campaign_leads WHERE campaign_id=?", (row["id"],)).fetchone()[0])
            d["hot_count"] = int(con.execute(
                """SELECT COUNT(*) FROM campaign_leads cl JOIN leads l ON l.domain=cl.domain
                   WHERE cl.campaign_id=? AND l.error IS NULL AND (l.opportunity_score>=75 OR (l.opportunity_confidence=0 AND l.rank_score>=70))""",
                (row["id"],),
            ).fetchone()[0])
            d["latest_run_id"] = campaign_latest_run_id(con, int(row["id"]))
            d["evaluated_count"] = campaign_evaluation_count(con, int(row["id"]))
            d["rejected_count"] = campaign_evaluation_count(con, int(row["id"]), matched=False)
            if d["latest_run_id"] is not None:
                d["last_matched_count"] = campaign_evaluation_count(con, int(row["id"]), matched=True, run_id=int(d["latest_run_id"]))
                d["last_rejected_count"] = campaign_evaluation_count(con, int(row["id"]), matched=False, run_id=int(d["latest_run_id"]))
            else:
                d["last_matched_count"] = d["last_rejected_count"] = 0
            try:
                d["filters"] = json.loads(row["filters_json"] or "{}")
            except Exception:
                d["filters"] = {}
            out.append(d)
        return out
    finally:
        con.close()


def create_campaign_from_ui(name: str, filters: dict[str, Any], target_limit: int) -> int:
    con = connect()
    try:
        cid = create_campaign(con, name, filters, owner_user_id="desktop", target_limit=int(target_limit))
        from .campaign_storage import ensure_campaign_layout
        ensure_campaign_layout(con, cid)
        return cid
    finally:
        con.close()


def update_campaign_from_ui(campaign_id: int, name: str, filters: dict[str, Any], target_limit: int) -> None:
    con = connect()
    try:
        update_campaign(con, int(campaign_id), name=name, filters=filters, target_limit=int(target_limit))
        from .campaign_storage import ensure_campaign_layout
        ensure_campaign_layout(con, int(campaign_id))
    finally:
        con.close()


def delete_campaign_from_ui(campaign_id: int) -> None:
    con = connect()
    try:
        delete_campaign(con, int(campaign_id))
    finally:
        con.close()


def campaign_rows(campaign_id: int, limit: int = 100000) -> list[dict[str, Any]]:
    con = connect()
    try:
        return _rows_to_dicts(campaign_leads(con, int(campaign_id), int(limit)))
    finally:
        con.close()


def campaign_payload(campaign_id: int) -> dict[str, Any] | None:
    con = connect()
    try:
        row = get_campaign(con, int(campaign_id))
        if not row:
            return None
        d = dict(row)
        try:
            d["filters"] = json.loads(d.get("filters_json") or "{}")
        except Exception:
            d["filters"] = {}
        d["latest_run_id"] = campaign_latest_run_id(con, int(campaign_id))
        d["matched_count"] = campaign_evaluation_count(con, int(campaign_id), matched=True)
        d["rejected_count"] = campaign_evaluation_count(con, int(campaign_id), matched=False)
        return d
    finally:
        con.close()


def crm_columns(limit_each: int = 100) -> dict[str, list[dict[str, Any]]]:
    con = connect()
    try:
        out: dict[str, list[dict[str, Any]]] = {}
        for status in STATUS_LABELS:
            variants = status_db_values(status)
            placeholders = ",".join("?" for _ in variants)
            rows = con.execute(
                f"""SELECT rowid AS id,* FROM leads WHERE error IS NULL AND status IN ({placeholders})
                    ORDER BY rank_score DESC,scanned_at DESC LIMIT ?""",
                (*variants, int(limit_each)),
            ).fetchall()
            out[status] = _rows_to_dicts(rows)
        return out
    finally:
        con.close()


def analytics_payload(days: int | None = None) -> dict[str, Any]:
    """Current outcomes for companies first added during the selected cohort."""
    if days not in (None,7,30,90):raise ValueError('Недоступный период')
    con=connect()
    try:
        clause="julianday(first_seen_at)>=julianday('now',?)" if days else '1=1'
        params=[f'-{days} days'] if days else []
        def scalar(expr,extra='1=1'):
            return con.execute('SELECT '+expr+' FROM leads WHERE '+clause+' AND '+extra,params).fetchone()[0]
        raw=con.execute('SELECT status,COUNT(*) AS n FROM leads WHERE '+clause+' GROUP BY status',params).fetchall()
        counts={}
        for row in raw:
            key=normalize_status(row['status']); counts[key]=counts.get(key,0)+row['n']
        def count(*states):return sum(counts.get(state,0) for state in states)
        responded=('REPLIED','INTERESTED','CALL_SCHEDULED','PROPOSAL_SENT','WON')
        replies=count(*responded); contacted=count('CONTACTED',*responded); analyzed=int(scalar('COUNT(*)','opportunity_confidence>0'))
        demo_sql='SELECT COUNT(DISTINCT d.lead_domain) FROM demos d JOIN leads l ON l.domain=d.lead_domain WHERE '+clause
        demos=int(con.execute(demo_sql,params).fetchone()[0])
        demo_audited=int(con.execute(demo_sql+' AND opportunity_confidence>0',params).fetchone()[0])
        data=dict(total=int(scalar('COUNT(*)')),sold=count('WON'),interested=count('INTERESTED','CALL_SCHEDULED','PROPOSAL_SENT'),
                  called=contacted,by_status=counts,team=[],period_days=days,
                  live=int(scalar('COUNT(*)','error IS NULL')),with_phone=int(scalar('COUNT(*)',"phones_json NOT IN ('[]','') AND error IS NULL")),
                  strong=int(scalar('COUNT(*)','error IS NULL AND (opportunity_score>=75 OR (opportunity_confidence=0 AND rank_score>=70))')),
                  revenue=float(scalar('COALESCE(SUM(deal_amount),0)',"status IN ('WON','sold')")),
                  without_website=int(scalar('COUNT(*)',"website_status='no_website'")),
                  avg_opportunity=scalar('ROUND(AVG(opportunity_score),1)','opportunity_confidence>0'),
                  reply_numerator=replies,reply_denominator=contacted,demo_numerator=demo_audited,demo_denominator=analyzed,
                  reply_rate=round(replies*100/contacted,1) if contacted else None,demo_rate=round(demo_audited*100/analyzed,1) if analyzed else None)
        data['by_niche']=[dict(x) for x in con.execute('SELECT niche,COUNT(*) AS count,ROUND(AVG(rank_score),1) AS avg_score FROM leads WHERE '+clause+' AND error IS NULL GROUP BY niche ORDER BY count DESC LIMIT 15',params)]
        data['funnel']=[('Найдено',data['total']),('Проанализировано',analyzed),('Подходят',count('FIT','HOT','DEMO_CREATED','READY_TO_CONTACT','CONTACTED',*responded)),('Демо',demos),('Контакт',contacted),('Ответ',replies),('Интерес',data['interested']),('Сделки',data['sold'])]
        return data
    finally:con.close()


def export_view(view: str, *, run_id: int | None = None, fmt: str = "xlsx") -> Path:
    rows, _ = list_leads(view=view, limit=100000, offset=0, run_id=run_id)
    # exporter expects sqlite-row-like mappings; dicts work for field access.
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = "xlsx" if fmt == "xlsx" else "csv"
    path = settings.exports_dir / f"sitecta_{view}_{stamp}.{suffix}"
    return export_xlsx(rows, path) if fmt == "xlsx" else export_csv(rows, path)


def pending_reminders(limit: int = 10) -> list[dict[str, Any]]:
    con = connect()
    try:
        now = datetime.now(timezone.utc).isoformat()
        rows = con.execute(
            """SELECT r.*,l.rowid AS lead_id,l.company,l.title,l.phones_json,l.rank_score
               FROM reminders r JOIN leads l ON l.domain=r.domain
               WHERE r.status='pending' ORDER BY r.due_at LIMIT ?""",
            (int(limit),),
        ).fetchall()
        out = _rows_to_dicts(rows)
        for item in out:
            item["is_due"] = str(item.get("due_at") or "") <= now
        return out
    finally:
        con.close()
