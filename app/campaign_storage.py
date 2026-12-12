from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .exporter import export_csv, export_xlsx


def _filters(row: Any) -> dict:
    try:
        return json.loads(row["filters_json"] or "{}")
    except Exception:
        return {}


def campaign_output_path(con, campaign_id: int) -> Path | None:
    from .config import settings
    if settings.investor_demo:
        return settings.concepts_dir / 'campaigns' / str(int(campaign_id))
    row = con.execute("SELECT * FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()
    if not row:
        return None
    raw = ""
    try:
        raw = str(row["output_dir"] or "").strip()
    except Exception:
        pass
    if not raw:
        raw = str(_filters(row).get("output_dir") or "").strip()
    return Path(raw).expanduser() if raw else None


def campaign_subdir(con, campaign_id: int, name: str) -> Path | None:
    root = campaign_output_path(con, campaign_id)
    if not root:
        return None
    path = root / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_campaign_layout(con, campaign_id: int) -> Path | None:
    root = campaign_output_path(con, campaign_id)
    if not root:
        return None
    root.mkdir(parents=True, exist_ok=True)
    for name in ("screenshots", "demos", "exports", "logs"):
        (root / name).mkdir(parents=True, exist_ok=True)
    write_campaign_manifest(con, campaign_id)
    return root


def write_campaign_manifest(con, campaign_id: int) -> Path | None:
    root = campaign_output_path(con, campaign_id)
    if not root:
        return None
    root.mkdir(parents=True, exist_ok=True)
    row = con.execute("SELECT * FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()
    if not row:
        return None
    payload = dict(row)
    payload["filters"] = _filters(row)
    payload.pop("filters_json", None)
    for key in ("sources_json", "pipeline_json"):
        if key in payload:
            try:
                payload[key.removesuffix("_json")] = json.loads(payload.get(key) or "[]")
            except Exception:
                pass
    path = root / "campaign.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path


def export_campaign_snapshot(con, campaign_id: int) -> dict[str, str]:
    root = ensure_campaign_layout(con, campaign_id)
    if not root:
        return {}
    rows = con.execute(
        """SELECT l.rowid AS id,l.* FROM campaign_leads cl
           JOIN leads l ON l.domain=cl.domain
           WHERE cl.campaign_id=? AND l.error IS NULL
           ORDER BY l.rank_score DESC,l.scanned_at DESC""",
        (int(campaign_id),),
    ).fetchall()
    xlsx = export_xlsx(rows, root / "leads.xlsx")
    csv = export_csv(rows, root / "leads.csv")
    write_campaign_manifest(con, campaign_id)
    return {"xlsx": str(xlsx), "csv": str(csv), "root": str(root)}
