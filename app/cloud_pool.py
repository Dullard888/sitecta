from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .config import settings
from .device_identity import ensure_device_key, machine_fingerprint, sign_b64
from .license_client import _canon, app_version, require_license, LicenseError, verify_lease_envelope


def _state() -> dict[str, Any]:
    try:
        return json.loads(settings.license_installation_file.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _pool_path() -> Path:
    return settings.data_dir / "cloud_pool_current.txt"


def _grant_path(path: Path | None = None) -> Path:
    p = path or _pool_path()
    return p.with_suffix(p.suffix + ".grant.json")


def _cursor_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".cursor.json")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pending_chunk(path: Path) -> bool:
    """True when a previously issued server chunk still contains unprocessed lines."""
    if not path.exists() or path.stat().st_size == 0 or not _grant_path(path).exists():
        return False
    cursor = _cursor_path(path)
    if not cursor.exists():
        return True
    try:
        data = json.loads(cursor.read_text(encoding="utf-8"))
        return int(data.get("offset", 0) or 0) < path.stat().st_size
    except Exception:
        return True


def verify_cloud_pool_grant(path: Path) -> dict[str, Any]:
    grant_file = _grant_path(path)
    if not path.exists() or not grant_file.exists():
        raise LicenseError("Коммерческий пул не подписан сервером лицензий")
    try:
        envelope = json.loads(grant_file.read_text(encoding="utf-8"))
        payload = verify_lease_envelope(envelope)
    except Exception as exc:
        raise LicenseError("Подпись cloud-pool grant не прошла проверку") from exc
    if payload.get("kind") != "pool_grant":
        raise LicenseError("Некорректный тип cloud-pool grant")
    if not str(payload.get("grant_id") or "").strip() or not str(payload.get("lease_expires_at") or "").strip():
        raise LicenseError("Устаревший cloud-pool grant без глобальной аренды доменов")
    state = _state()
    if str(payload.get("installation_id") or "") != str(state.get("installation_id") or ""):
        raise LicenseError("Cloud-pool grant выдан другому устройству")
    exp_raw = str(payload.get("grant_expires_at") or "")
    try:
        exp = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) >= exp:
            raise LicenseError("Cloud-pool grant истёк; получи свежий пул")
    except LicenseError:
        raise
    except Exception as exc:
        raise LicenseError("Некорректный срок cloud-pool grant") from exc
    raw = path.read_bytes()
    if _sha256_bytes(raw) != str(payload.get("domains_sha256") or "").lower():
        raise LicenseError("Cloud-pool файл изменён после выдачи сервером")
    return payload


async def fetch_cloud_domains(limit: int, *, source: str = "priority", tlds: tuple[str, ...] | list[str] = ()) -> tuple[list[str], dict[str, Any], dict[str, Any]]:
    await require_license("cloud_pool")
    state = _state()
    iid = state.get("installation_id")
    if not iid:
        raise LicenseError("No installation id")
    clean_tlds = []
    for raw in tlds or ():
        tld = str(raw or "").lower().lstrip(".")
        try:
            tld = tld.encode("idna").decode("ascii")
        except Exception:
            pass
        if tld and tld not in clean_tlds:
            clean_tlds.append(tld)
    if clean_tlds and source == "priority":
        source = "priority|" + ",".join(sorted(clean_tlds))
    payload = {
        "installation_id": iid,
        "fingerprint": machine_fingerprint(),
        "limit": int(limit),
        "source": source,
        "tlds": clean_tlds,
        "timestamp": int(time.time()),
        "nonce": secrets.token_urlsafe(18),
        "app_version": app_version(),
    }
    sig = sign_b64(ensure_device_key(), _canon(payload))
    async with httpx.AsyncClient(timeout=max(20, settings.license_request_timeout)) as c:
        r = await c.post(f"{settings.license_server_url}/v1/pool/next", json={"payload": payload, "signature": sig})
        if r.status_code >= 400:
            raise LicenseError(f"Cloud pool HTTP {r.status_code}: {r.text[:500]}")
        envelope = r.json()
    grant = verify_lease_envelope(envelope)
    if grant.get("kind") != "pool_grant" or str(grant.get("installation_id")) != str(iid):
        raise LicenseError("Invalid signed cloud pool response")
    if not str(grant.get("grant_id") or "").strip() or not str(grant.get("lease_expires_at") or "").strip():
        raise LicenseError("Сервер cloud-pool требует обновления: нет глобальной аренды доменов")
    domains = [str(x).strip().lower() for x in grant.get("domains", []) if str(x).strip()]
    return domains, envelope, grant


async def prepare_cloud_pool_file(limit: int, *, reuse_pending: bool = True, tlds: tuple[str, ...] | list[str] = ()) -> Path:
    """Return a signed server-issued pool file.

    If a previous chunk was only partly scanned, reuse it while its signed global
    lease is still valid. Once the lease expires, request a fresh server allocation so
    the client never scans a domain that may already have been reassigned.
    """
    clean = [str(x).lower().lstrip(".") for x in (tlds or ()) if str(x).strip()]
    suffix = "_" + "_".join(sorted(clean)) if clean else ""
    path = settings.data_dir / f"cloud_pool_current{suffix}.txt"
    if reuse_pending and _pending_chunk(path):
        try:
            verify_cloud_pool_grant(path)
            return path
        except Exception:
            # The subscription itself is checked again below; an expired grant may be
            # refreshed by requesting a new server chunk. Old processed data is kept in DB.
            pass

    domains, envelope, grant = await fetch_cloud_domains(limit, tlds=tlds)
    raw = ("\n".join(domains) + ("\n" if domains else "")).encode("utf-8")
    if _sha256_bytes(raw) != str(grant.get("domains_sha256") or "").lower():
        raise LicenseError("Server pool hash mismatch")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    grant_file = _grant_path(path)
    grant_tmp = grant_file.with_suffix(grant_file.suffix + ".tmp")
    grant_tmp.write_text(json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8")
    grant_tmp.replace(grant_file)
    _cursor_path(path).unlink(missing_ok=True)
    return path


def _domains_through_offset(path: Path, safe_offset: int) -> list[str]:
    """Return complete domain lines whose ending byte offset is <= safe_offset."""
    if safe_offset <= 0 or not path.exists():
        return []
    out: list[str] = []
    with path.open("rb") as fh:
        while fh.tell() < safe_offset:
            line = fh.readline()
            if not line:
                break
            end = fh.tell()
            if end > safe_offset:
                break
            domain = line.decode("utf-8", errors="ignore").strip().lower()
            if domain:
                out.append(domain)
    return list(dict.fromkeys(out))


async def acknowledge_cloud_pool_progress(path: Path, safe_offset: int) -> dict[str, Any]:
    """Tell the server which leased domains were durably processed.

    The acknowledgement is tied to the signed grant_id, so a stale client can never
    mark a domain that has already been re-leased to another installation.
    """
    grant = verify_cloud_pool_grant(path)
    grant_id = str(grant.get("grant_id") or "").strip()
    if not grant_id:
        raise LicenseError("Cloud-pool grant не поддерживает глобальную дедупликацию")
    processed = _domains_through_offset(path, int(safe_offset or 0))
    if not processed:
        return {"ok": True, "processed": 0, "grant_id": grant_id}

    state = _state()
    iid = state.get("installation_id")
    if not iid:
        raise LicenseError("No installation id")
    payload = {
        "installation_id": iid,
        "fingerprint": machine_fingerprint(),
        "grant_id": grant_id,
        "processed": processed,
        "release": [],
        "timestamp": int(time.time()),
        "nonce": secrets.token_urlsafe(18),
        "app_version": app_version(),
    }
    sig = sign_b64(ensure_device_key(), _canon(payload))
    async with httpx.AsyncClient(timeout=max(20, settings.license_request_timeout)) as c:
        r = await c.post(f"{settings.license_server_url}/v1/pool/ack", json={"payload": payload, "signature": sig})
        if r.status_code >= 400:
            raise LicenseError(f"Cloud pool ACK HTTP {r.status_code}: {r.text[:500]}")
        data = r.json()
    return data if isinstance(data, dict) else {"ok": True, "processed": len(processed)}

