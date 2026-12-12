from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db import connect


def make_cache_key(provider: str, url: str, params: dict[str, Any]) -> str:
    stable = json.dumps([provider, url, sorted((str(k), str(v)) for k, v in params.items())], ensure_ascii=False)
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()


def cache_get(key: str) -> dict[str, Any] | None:
    con = connect()
    try:
        row = con.execute(
            "SELECT payload_json FROM api_cache WHERE cache_key=? AND expires_at>?",
            (key, datetime.now(timezone.utc).isoformat()),
        ).fetchone()
        return json.loads(row[0]) if row else None
    except Exception:
        return None
    finally:
        con.close()


def cache_put(key: str, provider: str, payload: dict[str, Any], ttl_hours: int, status_code: int = 200) -> None:
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=max(1, int(ttl_hours)))
    con = connect()
    try:
        con.execute(
            """INSERT INTO api_cache(cache_key,provider,payload_json,status_code,created_at,expires_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,
                   status_code=excluded.status_code,created_at=excluded.created_at,expires_at=excluded.expires_at""",
            (key, provider, json.dumps(payload, ensure_ascii=False), int(status_code), now.isoformat(), expires.isoformat()),
        )
        con.commit()
    finally:
        con.close()
