from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import settings
from .naming import renamed_media_path

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS leads (
    domain TEXT PRIMARY KEY,
    final_url TEXT,
    title TEXT,
    h1 TEXT,
    description TEXT,
    company TEXT,
    city TEXT,
    niche TEXT,

    design_score INTEGER NOT NULL DEFAULT 0,
    business_score INTEGER NOT NULL DEFAULT 0,
    need_score INTEGER NOT NULL DEFAULT 0,
    money_score INTEGER NOT NULL DEFAULT 0,
    contact_score INTEGER NOT NULL DEFAULT 0,
    alive_score INTEGER NOT NULL DEFAULT 0,
    lead_score INTEGER NOT NULL DEFAULT 0,
    model_score INTEGER,
    rank_score INTEGER NOT NULL DEFAULT 0,
    visual_score INTEGER,

    pagespeed_performance INTEGER,
    pagespeed_accessibility INTEGER,
    pagespeed_best_practices INTEGER,
    pagespeed_seo INTEGER,

    emails_json TEXT NOT NULL DEFAULT '[]',
    phones_json TEXT NOT NULL DEFAULT '[]',
    telegram_json TEXT NOT NULL DEFAULT '[]',
    vk_json TEXT NOT NULL DEFAULT '[]',
    max_json TEXT NOT NULL DEFAULT '[]',
    contact_pages_json TEXT NOT NULL DEFAULT '[]',
    reasons_json TEXT NOT NULL DEFAULT '[]',
    vision_notes_json TEXT NOT NULL DEFAULT '[]',
    features_json TEXT NOT NULL DEFAULT '{}',
    pitch_json TEXT NOT NULL DEFAULT '[]',

    mobile_screenshot_path TEXT,
    desktop_screenshot_path TEXT,
    concept_path TEXT,

    status TEXT NOT NULL DEFAULT 'new',
    note TEXT NOT NULL DEFAULT '',
    assigned_to TEXT,
    next_contact_at TEXT,
    deal_amount REAL,
    duplicate_of TEXT,
    batch_id INTEGER,
    last_run_id INTEGER,

    http_status INTEGER,
    error TEXT,
    first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    scanned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    times_scanned INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_leads_rank ON leads(rank_score DESC);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
CREATE INDEX IF NOT EXISTS idx_leads_scanned ON leads(scanned_at DESC);
CREATE INDEX IF NOT EXISTS idx_leads_duplicate ON leads(duplicate_of);

CREATE TABLE IF NOT EXISTS lead_contacts (
    domain TEXT NOT NULL,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY(domain, kind, value),
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_contact_lookup ON lead_contacts(kind, value);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    source TEXT,
    requested_limit INTEGER,
    total INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    strong INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'running'
);

CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    scan_run_id INTEGER,
    title TEXT,
    min_score INTEGER NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(scan_run_id) REFERENCES scan_runs(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS batch_items (
    batch_id INTEGER NOT NULL,
    domain TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY(batch_id, domain),
    FOREIGN KEY(batch_id) REFERENCES batches(id) ON DELETE CASCADE,
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_batch_items_pos ON batch_items(batch_id, position);


CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    label INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    owner_user_id TEXT,
    filters_json TEXT NOT NULL DEFAULT '{}',
    source_mode TEXT NOT NULL DEFAULT 'priority',
    target_limit INTEGER NOT NULL DEFAULT 5000,
    output_dir TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS campaign_leads (
    campaign_id INTEGER NOT NULL,
    domain TEXT NOT NULL,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(campaign_id, domain),
    FOREIGN KEY(campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE,
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS campaign_evaluations (
    campaign_id INTEGER NOT NULL,
    domain TEXT NOT NULL,
    run_id INTEGER NOT NULL,
    matched INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    evaluated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(campaign_id, domain, run_id),
    FOREIGN KEY(campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE,
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE,
    FOREIGN KEY(run_id) REFERENCES scan_runs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_campaign_eval_scope ON campaign_evaluations(campaign_id, run_id, matched);
CREATE TABLE IF NOT EXISTS lead_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    scanned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    rank_score INTEGER, need_score INTEGER, money_score INTEGER, contact_score INTEGER, alive_score INTEGER,
    final_url TEXT, phones_json TEXT NOT NULL DEFAULT '[]', emails_json TEXT NOT NULL DEFAULT '[]',
    reasons_json TEXT NOT NULL DEFAULT '[]', features_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_snapshots_domain_time ON lead_snapshots(domain, scanned_at DESC);
CREATE TABLE IF NOT EXISTS crm_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    user_id TEXT,
    event_type TEXT NOT NULL,
    old_value TEXT, new_value TEXT, meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    user_id TEXT,
    due_at TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_at TEXT,
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, due_at);
CREATE TABLE IF NOT EXISTS team_members (
    user_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'sales',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS blocklist (
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'block',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(kind, value, mode)
);
CREATE TABLE IF NOT EXISTS learning_profiles (
    user_id TEXT PRIMARY KEY,
    weights_json TEXT NOT NULL DEFAULT '{}',
    sample_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS user_rankings (
    user_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    model_score INTEGER,
    rank_score INTEGER NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(user_id, domain),
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_user_rankings_score ON user_rankings(user_id,rank_score DESC);
CREATE TABLE IF NOT EXISTS integration_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    target TEXT NOT NULL,
    external_id TEXT,
    status TEXT NOT NULL,
    response_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

# Growth Engine tables deliberately extend the established database instead of
# replacing it. This keeps every 3.x lead, screenshot, campaign and CRM event
# available after an in-place upgrade.
GROWTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS niche_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    commercial_signals_json TEXT NOT NULL DEFAULT '[]',
    conversion_signals_json TEXT NOT NULL DEFAULT '[]',
    recommended_blocks_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS lead_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    campaign_id INTEGER,
    provider TEXT NOT NULL,
    provider_id TEXT,
    source_url TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    verified_at TEXT,
    UNIQUE(provider, provider_id),
    FOREIGN KEY(domain) REFERENCES leads(domain) ON DELETE CASCADE,
    FOREIGN KEY(campaign_id) REFERENCES campaigns(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_lead_sources_domain ON lead_sources(domain);
CREATE INDEX IF NOT EXISTS idx_lead_sources_campaign ON lead_sources(campaign_id);

CREATE TABLE IF NOT EXISTS domains (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    raw_value TEXT NOT NULL,
    unicode_domain TEXT,
    ascii_domain TEXT,
    normalized_url TEXT,
    is_primary INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(lead_domain, ascii_domain),
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    normalized_value TEXT NOT NULL,
    source_provider TEXT,
    verified_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(lead_domain, kind, normalized_value),
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_contacts_identity ON contacts(kind, normalized_value);

CREATE TABLE IF NOT EXISTS ratings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    provider TEXT NOT NULL,
    rating REAL,
    review_count INTEGER,
    source_url TEXT,
    verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(lead_domain, provider),
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    campaign_id INTEGER,
    audit_version TEXT NOT NULL DEFAULT '2.0',
    status TEXT NOT NULL DEFAULT 'running',
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE,
    FOREIGN KEY(campaign_id) REFERENCES campaigns(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS audit_findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_run_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    code TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    evidence TEXT NOT NULL,
    source_url TEXT,
    confidence REAL NOT NULL DEFAULT 1.0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(audit_run_id) REFERENCES audit_runs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_audit_findings_run ON audit_findings(audit_run_id);
CREATE VIEW IF NOT EXISTS findings AS SELECT * FROM audit_findings;

CREATE TABLE IF NOT EXISTS sales_gaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_run_id INTEGER NOT NULL,
    lead_domain TEXT NOT NULL,
    gap_type TEXT NOT NULL,
    severity INTEGER NOT NULL,
    title TEXT NOT NULL,
    evidence TEXT NOT NULL,
    impact TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(audit_run_id) REFERENCES audit_runs(id) ON DELETE CASCADE,
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sales_gaps_lead ON sales_gaps(lead_domain, severity DESC);

CREATE TABLE IF NOT EXISTS opportunity_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    audit_run_id INTEGER,
    total INTEGER NOT NULL,
    business_activity INTEGER NOT NULL,
    conversion_gap INTEGER NOT NULL,
    reachability INTEGER NOT NULL,
    demo_potential INTEGER NOT NULL,
    commercial_potential INTEGER NOT NULL,
    confidence INTEGER NOT NULL,
    explanation_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE,
    FOREIGN KEY(audit_run_id) REFERENCES audit_runs(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_opportunity_score_lead ON opportunity_scores(lead_domain, id DESC);

CREATE TABLE IF NOT EXISTS recommendations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    audit_run_id INTEGER,
    priority INTEGER NOT NULL DEFAULT 50,
    title TEXT NOT NULL,
    rationale TEXT NOT NULL,
    action TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE,
    FOREIGN KEY(audit_run_id) REFERENCES audit_runs(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS demos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    design_seed TEXT NOT NULL,
    archetype TEXT NOT NULL,
    output_dir TEXT NOT NULL,
    index_path TEXT NOT NULL,
    preview_path TEXT,
    zip_path TEXT,
    facts_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'ready',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS outreach_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    channel TEXT NOT NULL,
    angle TEXT NOT NULL,
    subject TEXT,
    body TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    variant_score INTEGER NOT NULL DEFAULT 0,
    dedupe_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_at TEXT,
    UNIQUE(lead_domain, channel, dedupe_key),
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    outreach_message_id INTEGER,
    sequence_no INTEGER NOT NULL,
    due_at TEXT,
    channel TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE,
    FOREIGN KEY(outreach_message_id) REFERENCES outreach_messages(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS funnel_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    campaign_id INTEGER,
    from_status TEXT,
    to_status TEXT NOT NULL,
    actor TEXT,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE,
    FOREIGN KEY(campaign_id) REFERENCES campaigns(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_funnel_events_lead ON funnel_events(lead_domain, created_at DESC);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_domain TEXT NOT NULL,
    author TEXT,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(lead_domain) REFERENCES leads(domain) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS api_cache (
    cache_key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status_code INTEGER NOT NULL DEFAULT 200,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_cache_expiry ON api_cache(expires_at);

CREATE TABLE IF NOT EXISTS settings_store (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    secret INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    secret INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS background_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type TEXT NOT NULL,
    entity_key TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    progress INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_background_jobs_state ON background_jobs(state, created_at);
CREATE INDEX IF NOT EXISTS idx_leads_opportunity ON leads(opportunity_score DESC);
CREATE INDEX IF NOT EXISTS idx_leads_website_status ON leads(website_status);
"""

JSON_FIELDS = (
    "emails_json", "phones_json", "telegram_json", "vk_json", "max_json",
    "contact_pages_json", "reasons_json", "vision_notes_json", "features_json", "pitch_json",
)


def _rename_existing_file(old_value: str | None, domain: str, kind: str) -> str | None:
    if not old_value:
        return old_value
    old = Path(old_value)
    if not old.exists():
        return old_value
    target = renamed_media_path(old, domain, kind)
    if old.resolve() == target.resolve():
        return str(old)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            # Keep the already-normalized target; do not overwrite user files.
            return str(target)
        old.rename(target)
        return str(target)
    except OSError:
        return old_value


def _run_light_migrations(con: sqlite3.Connection) -> None:
    """Small idempotent migrations safe to run when an old BATTLE DB is opened."""
    key = "media_filenames_v25"
    done = con.execute("SELECT value FROM app_meta WHERE key=?", (key,)).fetchone()
    if done:
        return
    try:
        rows = con.execute(
            "SELECT domain,desktop_screenshot_path,mobile_screenshot_path,concept_path FROM leads"
        ).fetchall()
        for row in rows:
            desktop = _rename_existing_file(row["desktop_screenshot_path"], row["domain"], "desktop")
            mobile = _rename_existing_file(row["mobile_screenshot_path"], row["domain"], "mobile")
            concept = _rename_existing_file(row["concept_path"], row["domain"], "concept")
            con.execute(
                "UPDATE leads SET desktop_screenshot_path=?,mobile_screenshot_path=?,concept_path=? WHERE domain=?",
                (desktop, mobile, concept, row["domain"]),
            )
        con.execute("INSERT OR REPLACE INTO app_meta(key,value) VALUES(?,CURRENT_TIMESTAMP)", (key,))
        con.commit()
    except sqlite3.OperationalError:
        # Fresh/partial DB: schema creation will make the next connect succeed.
        con.rollback()


def _ensure_column(con: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _commercial_migrations(con: sqlite3.Connection) -> None:
    for name, ddl in (
        ("need_score", "INTEGER NOT NULL DEFAULT 0"),
        ("money_score", "INTEGER NOT NULL DEFAULT 0"),
        ("contact_score", "INTEGER NOT NULL DEFAULT 0"),
        ("alive_score", "INTEGER NOT NULL DEFAULT 0"),
        ("assigned_to", "TEXT"),
        ("next_contact_at", "TEXT"),
        ("deal_amount", "REAL"),
    ):
        _ensure_column(con, "leads", name, ddl)
    # Old feedback table had no user id; add it for per-user ranking profiles.
    _ensure_column(con, "feedback", "user_id", "TEXT")
    con.commit()


def _growth_migrations(con: sqlite3.Connection) -> None:
    """Idempotent 4.x migrations; never rebuild or truncate an existing table."""
    lead_columns = (
        ("lead_key", "TEXT"),
        ("website_status", "TEXT NOT NULL DEFAULT 'has_website'"),
        ("normalized_domain", "TEXT"),
        ("address", "TEXT"),
        ("latitude", "REAL"),
        ("longitude", "REAL"),
        ("rating", "REAL"),
        ("review_count", "INTEGER"),
        ("source_summary", "TEXT"),
        ("opportunity_score", "INTEGER NOT NULL DEFAULT 0"),
        ("opportunity_subscores_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("opportunity_confidence", "INTEGER NOT NULL DEFAULT 0"),
        ("strongest_gap", "TEXT"),
        ("demo_readiness", "INTEGER NOT NULL DEFAULT 0"),
    )
    for name, ddl in lead_columns:
        _ensure_column(con, "leads", name, ddl)
    for name, ddl in (
        ("goal", "TEXT"),
        ("offer", "TEXT"),
        ("geography", "TEXT"),
        ("sources_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("pipeline_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("output_dir", "TEXT"),
    ):
        _ensure_column(con, "campaigns", name, ddl)
    con.executescript(GROWTH_SCHEMA)
    already_applied = con.execute(
        "SELECT 1 FROM schema_migrations WHERE version=?", (400,)
    ).fetchone()
    con.execute("UPDATE leads SET lead_key=domain WHERE lead_key IS NULL OR lead_key=''")
    con.execute("UPDATE leads SET normalized_domain=domain WHERE normalized_domain IS NULL OR normalized_domain=''")
    status_map = {
        "new": "NEW", "selected": "FIT", "work": "ANALYZED",
        "called": "CONTACTED", "no_answer": "CONTACTED", "callback": "REPLIED",
        "interested": "INTERESTED", "proposal": "PROPOSAL_SENT",
        "negotiation": "PROPOSAL_SENT", "sold": "WON", "rejected": "LOST",
        "junk": "REJECTED",
    }
    # Preserve the historical lowercase storage contract for untouched scanner
    # leads. New CRM stages may be uppercase, and the UI normalizes both forms.
    # On an existing pre-4.0 database this one-time migration can still translate
    # legacy workflow states, but it must not rewrite newly inserted `new` rows on
    # every connection.
    if not already_applied:
        for old, new in status_map.items():
            con.execute("UPDATE leads SET status=? WHERE status=?", (new, old))
        con.execute(
            "INSERT OR IGNORE INTO schema_migrations(version,name) VALUES(?,?)",
            (400, "growth_engine_core"),
        )

    phones_applied = con.execute(
        "SELECT 1 FROM schema_migrations WHERE version=?", (401,)
    ).fetchone()
    if not phones_applied:
        from .phone_validation import filter_phones

        rows = con.execute(
            "SELECT domain,phones_json FROM leads WHERE phones_json NOT IN ('[]','')"
        ).fetchall()
        for row in rows:
            try:
                old_values = json.loads(row["phones_json"] or "[]")
            except Exception:
                old_values = []
            cleaned = filter_phones(old_values, domain=str(row["domain"] or ""))
            if cleaned == old_values:
                continue
            con.execute(
                "UPDATE leads SET phones_json=? WHERE domain=?",
                (_j(cleaned, []), row["domain"]),
            )
            con.execute(
                "DELETE FROM lead_contacts WHERE domain=? AND kind='phones'",
                (row["domain"],),
            )
            con.execute(
                "DELETE FROM contacts WHERE lead_domain=? AND kind='phone'",
                (row["domain"],),
            )
            for phone in cleaned:
                con.execute(
                    "INSERT OR IGNORE INTO lead_contacts(domain,kind,value) VALUES(?, 'phones', ?)",
                    (row["domain"], phone),
                )
                con.execute(
                    """INSERT OR IGNORE INTO contacts(
                           lead_domain,kind,value,normalized_value,source_provider,verified_at
                       ) VALUES(?, 'phone', ?, ?, 'migration', CURRENT_TIMESTAMP)""",
                    (row["domain"], phone, phone),
                )
        con.execute(
            "INSERT OR IGNORE INTO schema_migrations(version,name) VALUES(?,?)",
            (401, "market_phone_validation"),
        )
    con.commit()


def connect(path: Path | None = None) -> sqlite3.Connection:
    db_path = path or settings.db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    con.executescript(SCHEMA)
    _commercial_migrations(con)
    _growth_migrations(con)
    _run_light_migrations(con)
    return con


def _j(value: Any, default: Any) -> str:
    if value is None:
        value = default
    return json.dumps(value, ensure_ascii=False)


def get_lead(con: sqlite3.Connection, domain_or_id: str | int) -> sqlite3.Row | None:
    if isinstance(domain_or_id, int) or str(domain_or_id).isdigit():
        return con.execute("SELECT rowid AS id, * FROM leads WHERE rowid=?", (int(domain_or_id),)).fetchone()
    return con.execute("SELECT rowid AS id, * FROM leads WHERE domain=?", (str(domain_or_id).lower(),)).fetchone()


def should_skip(con: sqlite3.Connection, domain: str, days: int) -> bool:
    row = con.execute("SELECT scanned_at FROM leads WHERE domain=?", (domain,)).fetchone()
    if not row or not row[0]:
        return False
    try:
        stamp = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - stamp < timedelta(days=days)
    except Exception:
        return False


def _replace_contacts(con: sqlite3.Connection, domain: str, lead: dict[str, Any]) -> None:
    con.execute("DELETE FROM lead_contacts WHERE domain=?", (domain,))
    for kind in ("phones", "emails", "telegram", "vk", "max"):
        for value in lead.get(kind, []) or []:
            value = str(value).strip().lower() if kind == "emails" else str(value).strip()
            if value:
                con.execute(
                    "INSERT OR IGNORE INTO lead_contacts(domain,kind,value) VALUES(?,?,?)",
                    (domain, kind, value),
                )


def _refresh_duplicate(con: sqlite3.Connection, domain: str) -> None:
    peers = con.execute(
        """
        SELECT DISTINCT lc2.domain
        FROM lead_contacts lc1
        JOIN lead_contacts lc2 ON lc2.kind=lc1.kind AND lc2.value=lc1.value
        WHERE lc1.domain=? AND lc1.kind IN ('phones','emails')
        """,
        (domain,),
    ).fetchall()
    domains = [r[0] for r in peers]
    if not domains:
        con.execute("UPDATE leads SET duplicate_of=NULL WHERE domain=?", (domain,))
        return
    q = "SELECT domain,rank_score,first_seen_at FROM leads WHERE domain IN (%s) AND error IS NULL ORDER BY rank_score DESC, first_seen_at ASC" % (",".join("?" for _ in domains))
    ranked = con.execute(q, domains).fetchall()
    if not ranked:
        return
    canonical = ranked[0]["domain"]
    for row in ranked:
        con.execute("UPDATE leads SET duplicate_of=? WHERE domain=?", (None if row["domain"] == canonical else canonical, row["domain"]))


def upsert_lead(con: sqlite3.Connection, lead: dict[str, Any], run_id: int | None = None) -> None:
    domain = str(lead.get("domain") or "").lower().strip()
    if not domain:
        return
    payload = {
        "domain": domain,
        "final_url": lead.get("final_url"),
        "title": lead.get("title"),
        "h1": lead.get("h1"),
        "description": lead.get("description"),
        "company": lead.get("company"),
        "city": lead.get("city"),
        "niche": lead.get("niche"),
        "design_score": int(lead.get("design_score", 0) or 0),
        "business_score": int(lead.get("business_score", 0) or 0),
        "need_score": int(lead.get("need_score", lead.get("design_score", 0)) or 0),
        "money_score": int(lead.get("money_score", lead.get("business_score", 0)) or 0),
        "contact_score": int(lead.get("contact_score", 0) or 0),
        "alive_score": int(lead.get("alive_score", 0) or 0),
        "lead_score": int(lead.get("lead_score", 0) or 0),
        "model_score": lead.get("model_score"),
        "rank_score": int(lead.get("rank_score", lead.get("lead_score", 0)) or 0),
        "visual_score": lead.get("visual_score"),
        "pagespeed_performance": lead.get("pagespeed_performance"),
        "pagespeed_accessibility": lead.get("pagespeed_accessibility"),
        "pagespeed_best_practices": lead.get("pagespeed_best_practices"),
        "pagespeed_seo": lead.get("pagespeed_seo"),
        "emails_json": _j(lead.get("emails"), []),
        "phones_json": _j(lead.get("phones"), []),
        "telegram_json": _j(lead.get("telegram"), []),
        "vk_json": _j(lead.get("vk"), []),
        "max_json": _j(lead.get("max"), []),
        "contact_pages_json": _j(lead.get("contact_pages"), []),
        "reasons_json": _j(lead.get("reasons"), []),
        "vision_notes_json": _j(lead.get("vision_problems"), []),
        "features_json": _j(lead.get("features"), {}),
        "pitch_json": _j(lead.get("pitch"), []),
        "mobile_screenshot_path": lead.get("mobile_screenshot_path"),
        "desktop_screenshot_path": lead.get("desktop_screenshot_path"),
        "last_run_id": run_id,
        "http_status": lead.get("http_status"),
        "error": lead.get("error"),
    }
    con.execute(
        """
        INSERT INTO leads (
            domain,final_url,title,h1,description,company,city,niche,
            design_score,business_score,need_score,money_score,contact_score,alive_score,lead_score,model_score,rank_score,visual_score,
            pagespeed_performance,pagespeed_accessibility,pagespeed_best_practices,pagespeed_seo,
            emails_json,phones_json,telegram_json,vk_json,max_json,contact_pages_json,
            reasons_json,vision_notes_json,features_json,pitch_json,
            mobile_screenshot_path,desktop_screenshot_path,last_run_id,http_status,error
        ) VALUES (
            :domain,:final_url,:title,:h1,:description,:company,:city,:niche,
            :design_score,:business_score,:need_score,:money_score,:contact_score,:alive_score,:lead_score,:model_score,:rank_score,:visual_score,
            :pagespeed_performance,:pagespeed_accessibility,:pagespeed_best_practices,:pagespeed_seo,
            :emails_json,:phones_json,:telegram_json,:vk_json,:max_json,:contact_pages_json,
            :reasons_json,:vision_notes_json,:features_json,:pitch_json,
            :mobile_screenshot_path,:desktop_screenshot_path,:last_run_id,:http_status,:error
        )
        ON CONFLICT(domain) DO UPDATE SET
            final_url=excluded.final_url,title=excluded.title,h1=excluded.h1,description=excluded.description,
            company=excluded.company,city=excluded.city,niche=excluded.niche,
            design_score=excluded.design_score,business_score=excluded.business_score,
            need_score=excluded.need_score,money_score=excluded.money_score,contact_score=excluded.contact_score,alive_score=excluded.alive_score,
            lead_score=excluded.lead_score,model_score=excluded.model_score,rank_score=excluded.rank_score,
            visual_score=excluded.visual_score,
            pagespeed_performance=excluded.pagespeed_performance,
            pagespeed_accessibility=excluded.pagespeed_accessibility,
            pagespeed_best_practices=excluded.pagespeed_best_practices,pagespeed_seo=excluded.pagespeed_seo,
            emails_json=excluded.emails_json,phones_json=excluded.phones_json,
            telegram_json=excluded.telegram_json,vk_json=excluded.vk_json,max_json=excluded.max_json,
            contact_pages_json=excluded.contact_pages_json,reasons_json=excluded.reasons_json,
            vision_notes_json=excluded.vision_notes_json,features_json=excluded.features_json,pitch_json=excluded.pitch_json,
            mobile_screenshot_path=COALESCE(excluded.mobile_screenshot_path, leads.mobile_screenshot_path),
            desktop_screenshot_path=COALESCE(excluded.desktop_screenshot_path, leads.desktop_screenshot_path),
            last_run_id=excluded.last_run_id,
            http_status=excluded.http_status,error=excluded.error,
            scanned_at=CURRENT_TIMESTAMP,times_scanned=leads.times_scanned+1
        """,
        payload,
    )
    _replace_contacts(con, domain, lead)
    _refresh_duplicate(con, domain)
    con.execute(
        """INSERT INTO lead_snapshots(domain,rank_score,need_score,money_score,contact_score,alive_score,final_url,phones_json,emails_json,reasons_json,features_json)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (domain, payload["rank_score"], payload["need_score"], payload["money_score"], payload["contact_score"], payload["alive_score"],
         payload["final_url"], payload["phones_json"], payload["emails_json"], payload["reasons_json"], payload["features_json"]),
    )
    con.commit()


def start_run(con: sqlite3.Connection, source: str, requested_limit: int | None) -> int:
    cur = con.execute(
        "INSERT INTO scan_runs(source,requested_limit,status) VALUES(?,?, 'running')",
        (source, requested_limit),
    )
    con.commit()
    return int(cur.lastrowid)


def update_run(con: sqlite3.Connection, run_id: int, *, total: int | None = None, ok: int | None = None,
               failed: int | None = None, skipped: int | None = None, strong: int | None = None) -> None:
    fields, values = [], []
    for name, value in (("total", total), ("ok", ok), ("failed", failed), ("skipped", skipped), ("strong", strong)):
        if value is not None:
            fields.append(f"{name}=?")
            values.append(value)
    if fields:
        values.append(run_id)
        con.execute(f"UPDATE scan_runs SET {', '.join(fields)} WHERE id=?", values)
        con.commit()


def finish_run(con: sqlite3.Connection, run_id: int, status: str = "done") -> None:
    con.execute(
        "UPDATE scan_runs SET finished_at=CURRENT_TIMESTAMP,status=? WHERE id=?",
        (status, run_id),
    )
    con.commit()


def top_leads(
    con: sqlite3.Connection,
    n: int = 50,
    min_score: int = 0,
    status: str | None = "new",
    run_id: int | None = None,
    dedupe: bool = True,
    unseen_only: bool = False,
) -> list[sqlite3.Row]:
    where = ["error IS NULL", "rank_score>=?"]
    params: list[Any] = [min_score]
    if status and status != "all":
        aliases = {
            "new": ("new", "NEW"),
            "work": ("work", "ANALYZED", "FIT", "HOT"),
            "called": ("called", "CONTACTED"),
            "interested": ("interested", "INTERESTED"),
            "rejected": ("rejected", "LOST"),
            "sold": ("sold", "WON"),
        }.get(str(status), (str(status),))
        where.append("status IN (%s)" % ",".join("?" for _ in aliases))
        params.extend(aliases)
    if dedupe:
        where.append("duplicate_of IS NULL")
    if run_id is not None:
        where.append("last_run_id=?")
        params.append(run_id)
    if unseen_only:
        # A lead is considered already shown if it has ever been included in any batch.
        # batch_items is historical, unlike leads.batch_id, so this prevents repeats forever.
        where.append("NOT EXISTS (SELECT 1 FROM batch_items bi WHERE bi.domain=leads.domain)")
    params.append(max(1, int(n)))
    sql = (
        f"SELECT rowid AS id,* FROM leads WHERE {' AND '.join(where)} "
        "ORDER BY rank_score DESC, lead_score DESC, scanned_at DESC LIMIT ?"
    )
    return con.execute(sql, params).fetchall()


def create_batch(con: sqlite3.Connection, rows: Iterable[sqlite3.Row], title: str, min_score: int, scan_run_id: int | None = None) -> int:
    rows = list(rows)
    cur = con.execute(
        "INSERT INTO batches(scan_run_id,title,min_score,size) VALUES(?,?,?,?)",
        (scan_run_id, title, min_score, len(rows)),
    )
    batch_id = int(cur.lastrowid)
    for pos, row in enumerate(rows, start=1):
        con.execute(
            "INSERT OR IGNORE INTO batch_items(batch_id,domain,position) VALUES(?,?,?)",
            (batch_id, row["domain"], pos),
        )
        con.execute("UPDATE leads SET batch_id=? WHERE domain=?", (batch_id, row["domain"]))
    con.commit()
    return batch_id


def get_batch(con: sqlite3.Connection, batch_id: int) -> list[sqlite3.Row]:
    return con.execute(
        """
        SELECT l.rowid AS id,l.*,bi.position
        FROM batch_items bi JOIN leads l ON l.domain=bi.domain
        WHERE bi.batch_id=? ORDER BY bi.position
        """,
        (batch_id,),
    ).fetchall()


def last_batch_id(con: sqlite3.Connection) -> int | None:
    row = con.execute("SELECT id FROM batches ORDER BY id DESC LIMIT 1").fetchone()
    return int(row[0]) if row else None


def set_status(con: sqlite3.Connection, domain_or_id: str | int, status: str) -> sqlite3.Row | None:
    row = get_lead(con, domain_or_id)
    if not row:
        return None
    allowed = {"new", "work", "called", "interested", "rejected", "sold"}
    if status not in allowed:
        raise ValueError(f"unknown status: {status}")
    con.execute("UPDATE leads SET status=? WHERE domain=?", (status, row["domain"]))
    label = 0 if status == "rejected" else (1 if status in {"work", "called", "interested", "sold"} else None)
    if label is not None:
        con.execute(
            "INSERT INTO feedback(domain,label,status) VALUES(?,?,?)",
            (row["domain"], label, status),
        )
    con.commit()
    return get_lead(con, row["domain"])


def set_note(con: sqlite3.Connection, domain_or_id: str | int, note: str) -> sqlite3.Row | None:
    row = get_lead(con, domain_or_id)
    if not row:
        return None
    con.execute("UPDATE leads SET note=? WHERE domain=?", (note[:2000], row["domain"]))
    con.commit()
    return get_lead(con, row["domain"])


def stats(con: sqlite3.Connection) -> dict[str, int]:
    out: dict[str, int] = {}
    out["all"] = con.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    out["available"] = con.execute("SELECT COUNT(*) FROM leads WHERE error IS NULL").fetchone()[0]
    out["with_phone"] = con.execute("SELECT COUNT(DISTINCT domain) FROM lead_contacts WHERE kind='phones'").fetchone()[0]
    out["strong"] = con.execute("SELECT COUNT(*) FROM leads WHERE error IS NULL AND rank_score>=? AND duplicate_of IS NULL", (settings.batch_min_score,)).fetchone()[0]
    for status in ("new", "work", "called", "interested", "rejected", "sold"):
        out[status] = con.execute("SELECT COUNT(*) FROM leads WHERE status=?", (status,)).fetchone()[0]
    return out


def json_value(row: sqlite3.Row | dict, field: str, default: Any) -> Any:
    try:
        raw = row[field]
        return json.loads(raw or json.dumps(default))
    except Exception:
        return default

# --------------------------- Commercial product helpers ---------------------------

CRM_STATUSES = {
    "NEW", "ENRICHING", "ANALYZED", "REJECTED", "FIT", "HOT", "DEMO_CREATED",
    "READY_TO_CONTACT", "CONTACTED", "REPLIED", "INTERESTED", "CALL_SCHEDULED",
    "PROPOSAL_SENT", "WON", "LOST", "DO_NOT_CONTACT",
    # Accepted by the legacy API/importer during a gradual in-place upgrade.
    "new", "selected", "work", "called", "no_answer", "callback", "interested",
    "proposal", "negotiation", "sold", "rejected", "junk",
}


def create_campaign(con: sqlite3.Connection, name: str, filters: dict[str, Any] | None = None,
                    owner_user_id: str | None = None, target_limit: int = 5000,
                    source_mode: str = "priority") -> int:
    filters = dict(filters or {})
    output_dir = str(filters.get("output_dir") or "").strip() or None
    cur = con.execute(
        """INSERT INTO campaigns(name,owner_user_id,filters_json,target_limit,source_mode,goal,offer,geography,sources_json,output_dir)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (name.strip(), owner_user_id, _j(filters, {}), int(target_limit), source_mode,
         str(filters.get("goal") or ""), str(filters.get("offer") or ""),
         ", ".join([*(filters.get("cities") or []), *(filters.get("regions") or [])]),
         _j(filters.get("sources") or ["domain"], []), output_dir),
    )
    con.commit()
    return int(cur.lastrowid)


def list_campaigns(con: sqlite3.Connection, active_only: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM campaigns"
    params: tuple[Any, ...] = ()
    if active_only:
        sql += " WHERE status='active'"
    return con.execute(sql + " ORDER BY id DESC", params).fetchall()


def get_campaign(con: sqlite3.Connection, campaign_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()


def update_campaign_filters(con: sqlite3.Connection, campaign_id: int, filters: dict[str, Any]) -> None:
    con.execute("UPDATE campaigns SET filters_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (_j(filters, {}), int(campaign_id)))
    con.commit()


def update_campaign(
    con: sqlite3.Connection,
    campaign_id: int,
    *,
    name: str,
    filters: dict[str, Any],
    target_limit: int,
) -> None:
    filters = dict(filters or {})
    output_dir = str(filters.get("output_dir") or "").strip() or None
    con.execute(
        """UPDATE campaigns SET
               name=?,filters_json=?,target_limit=?,goal=?,offer=?,geography=?,sources_json=?,output_dir=?,updated_at=CURRENT_TIMESTAMP
           WHERE id=?""",
        (
            name.strip(), _j(filters, {}), int(target_limit),
            str(filters.get("goal") or ""), str(filters.get("offer") or ""),
            ", ".join([*(filters.get("cities") or []), *(filters.get("regions") or [])]),
            _j(filters.get("sources") or ["domain"], []), output_dir, int(campaign_id),
        ),
    )
    con.commit()


def delete_campaign(con: sqlite3.Connection, campaign_id: int) -> None:
    # Foreign keys remove only campaign membership/evaluations. The global lead
    # database is intentionally preserved.
    con.execute("DELETE FROM campaigns WHERE id=?", (int(campaign_id),))
    con.commit()


def add_campaign_leads(con: sqlite3.Connection, campaign_id: int, domains: Iterable[str]) -> int:
    n = 0
    for domain in domains:
        cur = con.execute("INSERT OR IGNORE INTO campaign_leads(campaign_id,domain) VALUES(?,?)", (campaign_id, domain))
        n += max(0, cur.rowcount)
    con.commit()
    return n


def campaign_leads(con: sqlite3.Connection, campaign_id: int, limit: int = 100000) -> list[sqlite3.Row]:
    return con.execute(
        """SELECT l.rowid AS id,l.* FROM campaign_leads cl JOIN leads l ON l.domain=cl.domain
           WHERE cl.campaign_id=? ORDER BY l.rank_score DESC,l.scanned_at DESC LIMIT ?""",
        (campaign_id, int(limit)),
    ).fetchall()


def record_campaign_evaluations(
    con: sqlite3.Connection, campaign_id: int, run_id: int, evaluations: Iterable[tuple[str, bool, str]]
) -> tuple[int, int]:
    matched = rejected = 0
    for domain, is_match, reason in evaluations:
        con.execute(
            """INSERT INTO campaign_evaluations(campaign_id,domain,run_id,matched,reason)
               VALUES(?,?,?,?,?)
               ON CONFLICT(campaign_id,domain,run_id) DO UPDATE SET
                   matched=excluded.matched,reason=excluded.reason,evaluated_at=CURRENT_TIMESTAMP""",
            (int(campaign_id), str(domain), int(run_id), 1 if is_match else 0, str(reason or "")),
        )
        if is_match:
            matched += 1
        else:
            rejected += 1
    con.commit()
    return matched, rejected


def campaign_latest_run_id(con: sqlite3.Connection, campaign_id: int) -> int | None:
    row = con.execute(
        "SELECT MAX(run_id) FROM campaign_evaluations WHERE campaign_id=?", (int(campaign_id),)
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def campaign_evaluation_rows(
    con: sqlite3.Connection, campaign_id: int, *, matched: bool | None = None,
    run_id: int | None = None, limit: int = 100000, offset: int = 0,
) -> list[sqlite3.Row]:
    """Return campaign audit rows without duplicating a domain across reruns.

    For an explicit run we show that run verbatim. For the long-lived campaign
    views we keep only the newest evaluation of each domain, so a site rescanned
    five times still appears once and its current match/reject reason wins.
    """
    params: list[Any] = []
    if run_id is not None:
        where = ["ce.campaign_id=?", "ce.run_id=?"]
        params.extend([int(campaign_id), int(run_id)])
        if matched is not None:
            where.append("ce.matched=?")
            params.append(1 if matched else 0)
        sql = f"""SELECT l.rowid AS id,l.*,ce.matched AS campaign_matched,
                         ce.reason AS campaign_reason,ce.run_id AS campaign_run_id
                  FROM campaign_evaluations ce
                  JOIN leads l ON l.domain=ce.domain
                  WHERE {' AND '.join(where)}
                  ORDER BY l.rank_score DESC,l.lead_score DESC,l.scanned_at DESC
                  LIMIT ? OFFSET ?"""
    else:
        match_sql = ""
        params.append(int(campaign_id))
        if matched is not None:
            match_sql = " AND ce.matched=?"
            params.append(1 if matched else 0)
        sql = f"""SELECT l.rowid AS id,l.*,ce.matched AS campaign_matched,
                         ce.reason AS campaign_reason,ce.run_id AS campaign_run_id
                  FROM campaign_evaluations ce
                  JOIN (
                      SELECT domain,MAX(run_id) AS latest_run_id
                      FROM campaign_evaluations
                      WHERE campaign_id=?
                      GROUP BY domain
                  ) latest ON latest.domain=ce.domain AND latest.latest_run_id=ce.run_id
                  JOIN leads l ON l.domain=ce.domain
                  WHERE ce.campaign_id=?{match_sql}
                  ORDER BY l.rank_score DESC,l.lead_score DESC,l.scanned_at DESC
                  LIMIT ? OFFSET ?"""
        # campaign_id is needed once inside the latest subquery and once outside.
        params.insert(1, int(campaign_id))
    params.extend([int(limit), int(offset)])
    return con.execute(sql, tuple(params)).fetchall()


def campaign_evaluation_count(
    con: sqlite3.Connection, campaign_id: int, *, matched: bool | None = None, run_id: int | None = None
) -> int:
    if run_id is not None:
        where = ["campaign_id=?", "run_id=?"]
        params: list[Any] = [int(campaign_id), int(run_id)]
        if matched is not None:
            where.append("matched=?")
            params.append(1 if matched else 0)
        row = con.execute(
            f"SELECT COUNT(*) FROM campaign_evaluations WHERE {' AND '.join(where)}", tuple(params)
        ).fetchone()
        return int(row[0] or 0) if row else 0

    params: list[Any] = [int(campaign_id), int(campaign_id)]
    match_sql = ""
    if matched is not None:
        match_sql = " AND ce.matched=?"
        params.append(1 if matched else 0)
    row = con.execute(
        f"""SELECT COUNT(*)
            FROM campaign_evaluations ce
            JOIN (
                SELECT domain,MAX(run_id) AS latest_run_id
                FROM campaign_evaluations
                WHERE campaign_id=?
                GROUP BY domain
            ) latest ON latest.domain=ce.domain AND latest.latest_run_id=ce.run_id
            WHERE ce.campaign_id=?{match_sql}""",
        tuple(params),
    ).fetchone()
    return int(row[0] or 0) if row else 0


def set_crm_status(con: sqlite3.Connection, domain_or_id: str | int, status: str, *, user_id: str | None = None,
                   note: str | None = None, deal_amount: float | None = None) -> sqlite3.Row | None:
    if status not in CRM_STATUSES:
        raise ValueError(f"Неизвестный этап воронки: {status}")
    row = get_lead(con, domain_or_id)
    if not row:
        return None
    old = row["status"]
    con.execute(
        "UPDATE leads SET status=?,note=COALESCE(?,note),deal_amount=COALESCE(?,deal_amount) WHERE domain=?",
        (status, note, deal_amount, row["domain"]),
    )
    con.execute(
        "INSERT INTO crm_events(domain,user_id,event_type,old_value,new_value,meta_json) VALUES(?,?,?,?,?,?)",
        (row["domain"], user_id, "status", old, status, _j({"deal_amount": deal_amount}, {})),
    )
    con.execute(
        "INSERT INTO funnel_events(lead_domain,from_status,to_status,actor,meta_json) VALUES(?,?,?,?,?)",
        (row["domain"], old, status, user_id, _j({"deal_amount": deal_amount}, {})),
    )
    if status in {'WON','LOST','REJECTED','DO_NOT_CONTACT','REPLIED','INTERESTED','CALL_SCHEDULED','PROPOSAL_SENT','sold','rejected','junk','interested','proposal','negotiation'}:
        con.execute("UPDATE followups SET status='stopped' WHERE lead_domain=? AND status='planned'",(row['domain'],))
    if status in {'DO_NOT_CONTACT','REJECTED','LOST','WON','sold','rejected','junk'}:
        con.execute('UPDATE leads SET next_contact_at=NULL WHERE domain=?',(row['domain'],))
        con.execute("UPDATE reminders SET status='cancelled' WHERE domain=? AND status='pending'",(row['domain'],))
    # Learning labels reflect quality judgement, not mere activity. A call/no-answer
    # should not teach the model that a lead is good or bad by itself.
    if status in {"REJECTED", "LOST", "DO_NOT_CONTACT", "rejected", "junk"}:
        label = 0
    elif status in {"FIT", "HOT", "INTERESTED", "PROPOSAL_SENT", "WON", "selected", "work", "interested", "proposal", "negotiation", "sold"}:
        label = 1
    else:
        label = -1
    if label >= 0:
        con.execute("INSERT INTO feedback(domain,label,status,user_id) VALUES(?,?,?,?)", (row["domain"], label, status, user_id))
    con.commit()
    return get_lead(con, row["domain"])


def assign_lead(con: sqlite3.Connection, domain_or_id: str | int, user_id: str | None) -> sqlite3.Row | None:
    row = get_lead(con, domain_or_id)
    if not row:
        return None
    con.execute("UPDATE leads SET assigned_to=? WHERE domain=?", (user_id, row["domain"]))
    con.execute("INSERT INTO crm_events(domain,user_id,event_type,new_value) VALUES(?,?,?,?)", (row["domain"], user_id, "assigned", user_id))
    con.commit()
    return get_lead(con, row["domain"])


def upsert_team_member(con: sqlite3.Connection, user_id: str, display_name: str, role: str = "sales") -> None:
    con.execute(
        """INSERT INTO team_members(user_id,display_name,role,active) VALUES(?,?,?,1)
           ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name,role=excluded.role,active=1""",
        (str(user_id), display_name, role),
    )
    con.commit()


def list_team(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute("SELECT * FROM team_members WHERE active=1 ORDER BY role,display_name").fetchall()


def add_reminder(con: sqlite3.Connection, domain_or_id: str | int, due_at: str, text: str = "", user_id: str | None = None) -> int:
    row = get_lead(con, domain_or_id)
    if not row:
        raise ValueError("lead not found")
    cur = con.execute(
        "INSERT INTO reminders(domain,user_id,due_at,text,status) VALUES(?,?,?,?, 'pending')",
        (row["domain"], user_id, due_at, text),
    )
    con.execute("UPDATE leads SET next_contact_at=? WHERE domain=?", (due_at, row["domain"]))
    con.commit()
    return int(cur.lastrowid)


def due_reminders(con: sqlite3.Connection, now_iso: str) -> list[sqlite3.Row]:
    return con.execute(
        """SELECT r.*,l.rowid AS lead_id,l.company,l.title,l.phones_json,l.rank_score
           FROM reminders r JOIN leads l ON l.domain=r.domain
           WHERE r.status='pending' AND r.due_at<=? ORDER BY r.due_at""",
        (now_iso,),
    ).fetchall()


def mark_reminder_sent(con: sqlite3.Connection, reminder_id: int) -> None:
    con.execute("UPDATE reminders SET status='sent',sent_at=CURRENT_TIMESTAMP WHERE id=?", (reminder_id,))
    con.commit()


def add_list_rule(con: sqlite3.Connection, kind: str, value: str, mode: str = "block") -> None:
    if mode not in {"block", "allow"}:
        raise ValueError("mode must be block or allow")
    con.execute("INSERT OR IGNORE INTO blocklist(kind,value,mode) VALUES(?,?,?)", (kind, value.strip().lower(), mode))
    con.commit()


def remove_list_rule(con: sqlite3.Connection, kind: str, value: str, mode: str = "block") -> None:
    con.execute("DELETE FROM blocklist WHERE kind=? AND value=? AND mode=?", (kind, value.strip().lower(), mode))
    con.commit()


def matches_list_rules(con: sqlite3.Connection, *, domain: str, niche: str = "", city: str = "") -> tuple[bool, str | None]:
    rows = con.execute("SELECT kind,value,mode FROM blocklist").fetchall()
    values = {"domain": domain.lower(), "niche": (niche or "").lower(), "city": (city or "").lower()}
    allow_rules = [r for r in rows if r["mode"] == "allow"]
    if allow_rules and not any(r["value"] in values.get(r["kind"], "") for r in allow_rules):
        return False, "not in allowlist"
    for r in rows:
        if r["mode"] == "block" and r["value"] in values.get(r["kind"], ""):
            return False, f"blocked {r['kind']}:{r['value']}"
    return True, None


def search_leads(con: sqlite3.Connection, query: str = "", *, min_score: int = 0, niche: str = "", city: str = "",
                 status: str = "all", has_phone: bool | None = None, limit: int = 100) -> list[sqlite3.Row]:
    where = ["error IS NULL", "rank_score>=?"]
    params: list[Any] = [int(min_score)]
    if query:
        where.append("(domain LIKE ? OR title LIKE ? OR company LIKE ? OR phones_json LIKE ? OR emails_json LIKE ?)")
        q = f"%{query}%"
        params.extend([q, q, q, q, q])
    if niche:
        where.append("niche LIKE ?")
        params.append(f"%{niche}%")
    if city:
        where.append("city LIKE ?")
        params.append(f"%{city}%")
    if status != "all":
        where.append("status=?")
        params.append(status)
    if has_phone is True:
        where.append("phones_json NOT IN ('[]','')")
    elif has_phone is False:
        where.append("phones_json IN ('[]','')")
    params.append(int(limit))
    return con.execute(
        f"SELECT rowid AS id,* FROM leads WHERE {' AND '.join(where)} ORDER BY rank_score DESC,scanned_at DESC LIMIT ?",
        params,
    ).fetchall()


def lead_history(con: sqlite3.Connection, domain_or_id: str | int, limit: int = 20) -> list[sqlite3.Row]:
    row = get_lead(con, domain_or_id)
    if not row:
        return []
    return con.execute("SELECT * FROM lead_snapshots WHERE domain=? ORDER BY id DESC LIMIT ?", (row["domain"], int(limit))).fetchall()


def analytics_summary(con: sqlite3.Connection) -> dict[str, Any]:
    result: dict[str, Any] = {}
    result["total"] = con.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    result["live"] = con.execute("SELECT COUNT(*) FROM leads WHERE error IS NULL").fetchone()[0]
    result["strong"] = con.execute("SELECT COUNT(*) FROM leads WHERE error IS NULL AND (opportunity_score>=75 OR (opportunity_confidence=0 AND rank_score>=70))").fetchone()[0]
    result["with_phone"] = con.execute("SELECT COUNT(*) FROM leads WHERE error IS NULL AND phones_json NOT IN ('[]','')").fetchone()[0]
    result["sold"] = con.execute("SELECT COUNT(*) FROM leads WHERE status IN ('WON','sold')").fetchone()[0]
    result["interested"] = con.execute("SELECT COUNT(*) FROM leads WHERE status IN ('INTERESTED','CALL_SCHEDULED','PROPOSAL_SENT','interested','proposal','negotiation')").fetchone()[0]
    result["called"] = con.execute("SELECT COUNT(*) FROM leads WHERE status IN ('CONTACTED','REPLIED','INTERESTED','CALL_SCHEDULED','PROPOSAL_SENT','WON','called','no_answer','callback','interested','proposal','negotiation','sold')").fetchone()[0]
    result["revenue"] = con.execute("SELECT COALESCE(SUM(deal_amount),0) FROM leads WHERE status IN ('WON','sold')").fetchone()[0]
    result["by_status"] = {r[0]: r[1] for r in con.execute("SELECT status,COUNT(*) FROM leads GROUP BY status")}
    result["by_niche"] = [dict(r) for r in con.execute("SELECT niche,COUNT(*) AS count,ROUND(AVG(rank_score),1) AS avg_score FROM leads WHERE error IS NULL GROUP BY niche ORDER BY count DESC LIMIT 15")]
    return result


def list_list_rules(con: sqlite3.Connection, mode: str | None = None) -> list[sqlite3.Row]:
    if mode in {"block", "allow"}:
        return con.execute("SELECT * FROM blocklist WHERE mode=? ORDER BY kind,value", (mode,)).fetchall()
    return con.execute("SELECT * FROM blocklist ORDER BY mode,kind,value").fetchall()


def set_deal_amount(con: sqlite3.Connection, domain_or_id: str | int, amount: float, user_id: str | None = None) -> sqlite3.Row | None:
    row = get_lead(con, domain_or_id)
    if not row:
        return None
    con.execute("UPDATE leads SET deal_amount=? WHERE domain=?", (float(amount), row["domain"]))
    con.execute("INSERT INTO crm_events(domain,user_id,event_type,new_value,meta_json) VALUES(?,?,?,?,?)",
                (row["domain"], user_id, "deal_amount", str(float(amount)), _j({"amount": float(amount)}, {})))
    con.commit()
    return get_lead(con, row["domain"])


def team_performance(con: sqlite3.Connection) -> list[dict[str, Any]]:
    members = {str(r["user_id"]): dict(r) for r in list_team(con)}
    rows = con.execute(
        """SELECT COALESCE(assigned_to,'') AS user_id, COUNT(*) AS assigned,
                  SUM(CASE WHEN status IN ('called','no_answer','callback','interested','proposal','negotiation','sold') THEN 1 ELSE 0 END) AS contacted,
                  SUM(CASE WHEN status IN ('interested','proposal','negotiation') THEN 1 ELSE 0 END) AS interested,
                  SUM(CASE WHEN status='sold' THEN 1 ELSE 0 END) AS sold,
                  COALESCE(SUM(CASE WHEN status='sold' THEN deal_amount ELSE 0 END),0) AS revenue
           FROM leads WHERE assigned_to IS NOT NULL GROUP BY assigned_to ORDER BY sold DESC,contacted DESC"""
    ).fetchall()
    out=[]
    for r in rows:
        d=dict(r); meta=members.get(str(r["user_id"]), {})
        d["display_name"]=meta.get("display_name") or str(r["user_id"]); d["role"]=meta.get("role") or "sales"; out.append(d)
    return out
