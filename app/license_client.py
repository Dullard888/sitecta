from __future__ import annotations

import base64
import json
import os
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .config import settings
from .device_identity import ensure_device_key, machine_fingerprint, public_key_b64, sign_b64


class LicenseError(RuntimeError):
    pass


def app_version() -> str:
    try:
        return (settings.root / "VERSION.txt").read_text(encoding="utf-8").strip()
    except Exception:
        return "0.0.0"


def _canon(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _load_server_pub() -> Ed25519PublicKey:
    path = settings.license_public_key_file
    if not path.exists():
        raise LicenseError(
            f"Не найден публичный ключ лицензирования: {path}. "
            "Для сборки разработчика сначала запусти license_server/admin_cli.py init и tools/sync_license_public_key.py."
        )
    return serialization.load_pem_public_key(path.read_bytes())  # type: ignore[return-value]


def verify_lease_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    payload = envelope.get("payload")
    signature = envelope.get("signature")
    if not isinstance(payload, dict) or not isinstance(signature, str):
        raise LicenseError("Некорректный формат офлайн-лицензии")
    try:
        _load_server_pub().verify(base64.b64decode(signature), _canon(payload))
    except Exception as exc:
        raise LicenseError("Подпись лицензии не прошла проверку") from exc
    return payload


def _load_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_json(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def current_lease_payload() -> dict[str, Any] | None:
    if not settings.license_lease_cache.exists():
        return None
    env = _load_json(settings.license_lease_cache)
    if not env:
        return None
    try:
        return verify_lease_envelope(env)
    except LicenseError:
        return None


def _check_time_rollback(payload: dict[str, Any]) -> None:
    state = _load_json(settings.license_installation_file)
    last_server = _parse_dt(state.get("last_server_time"))
    now = _utcnow()
    if last_server and now < last_server - timedelta(minutes=10):
        raise LicenseError("Системные часы откатились назад. Нужна онлайн-проверка лицензии.")
    server_time = _parse_dt(payload.get("server_time"))
    if server_time:
        state["last_server_time"] = server_time.isoformat()
        _save_json(settings.license_installation_file, state)


def _version_tuple(value: str | None) -> tuple[int, ...]:
    import re
    return tuple(int(x) for x in re.findall(r"\d+", value or "")[:4]) or (0,)


def lease_is_usable(payload: dict[str, Any], feature: str | None = None) -> tuple[bool, str]:
    minimum = str(payload.get("min_client_version") or "")
    if minimum and _version_tuple(app_version()) < _version_tuple(minimum):
        return False, f"Требуется обновление приложения до {minimum} или новее"
    exp = _parse_dt(payload.get("lease_expires_at"))
    sub_exp = _parse_dt(payload.get("subscription_expires_at"))
    now = _utcnow()
    if sub_exp and now >= sub_exp:
        return False, "Подписка закончилась"
    if exp and now >= exp:
        grace_until = _parse_dt(payload.get("offline_grace_until"))
        if not grace_until or now >= grace_until:
            return False, "Локальная лицензия истекла — нужна связь с сервером лицензий"
    if payload.get("status") != "active":
        return False, "Лицензия отключена"
    if feature:
        features = payload.get("features") or []
        if "*" not in features and feature not in features:
            return False, f"Функция {feature} не входит в тариф"
    return True, "активна"


def _signed_device_request(data: dict[str, Any]) -> dict[str, Any]:
    private = ensure_device_key()
    body = dict(data)
    body["timestamp"] = int(time.time())
    body["nonce"] = secrets.token_urlsafe(18)
    body["app_version"] = app_version()
    sig = sign_b64(private, _canon(body))
    return {"payload": body, "signature": sig}


async def activate_license(license_key: str) -> dict[str, Any]:
    private = ensure_device_key()
    body = {
        "license_key": license_key.strip(),
        "device_public_key": public_key_b64(private),
        "fingerprint": machine_fingerprint(),
        "device_name": platform_device_name(),
        "app_version": app_version(),
    }
    async with httpx.AsyncClient(timeout=settings.license_request_timeout) as client:
        r = await client.post(f"{settings.license_server_url}/v1/license/activate", json=body)
        if r.status_code >= 400:
            raise LicenseError(_server_error(r))
        env = r.json()
    payload = verify_lease_envelope(env)
    state = _load_json(settings.license_installation_file)
    state.update({
        "installation_id": payload["installation_id"],
        "license_id": payload["license_id"],
        "device_public_key": public_key_b64(private),
        "fingerprint": machine_fingerprint(),
        "last_server_time": payload.get("server_time"),
    })
    _save_json(settings.license_installation_file, state)
    _save_json(settings.license_lease_cache, env)
    return payload


def platform_device_name() -> str:
    try:
        import platform
        return platform.node() or "Компьютер Windows"
    except Exception:
        return "Компьютер"


def _server_error(r: httpx.Response) -> str:
    try:
        data = r.json()
        if isinstance(data, dict):
            return str(data.get("detail") or data.get("error") or data)
    except Exception:
        pass
    return f"Сервер лицензий вернул HTTP {r.status_code}: {r.text[:500]}"


async def refresh_license() -> dict[str, Any]:
    state = _load_json(settings.license_installation_file)
    installation_id = state.get("installation_id")
    if not installation_id:
        raise LicenseError("Программа ещё не активирована")
    req = _signed_device_request({
        "installation_id": installation_id,
        "fingerprint": machine_fingerprint(),
    })
    async with httpx.AsyncClient(timeout=settings.license_request_timeout) as client:
        r = await client.post(f"{settings.license_server_url}/v1/license/lease", json=req)
        if r.status_code >= 400:
            raise LicenseError(_server_error(r))
        env = r.json()
    payload = verify_lease_envelope(env)
    _save_json(settings.license_lease_cache, env)
    state["last_server_time"] = payload.get("server_time")
    _save_json(settings.license_installation_file, state)
    return payload


async def require_license(feature: str | None = None, *, allow_offline: bool = True) -> dict[str, Any]:
    if not settings.licensing_required:
        # Intended only for internal source development. Commercial build script forces this to true.
        return {"status": "active", "features": ["*"], "plan": "internal"}
    payload = current_lease_payload()
    if payload:
        try:
            _check_time_rollback(payload)
        except LicenseError:
            payload = None
    if payload:
        ok, reason = lease_is_usable(payload, feature)
        exp = _parse_dt(payload.get("lease_expires_at"))
        if ok and exp and exp - _utcnow() > timedelta(minutes=settings.license_refresh_before_minutes):
            return payload
        if ok and allow_offline:
            try:
                return await refresh_license()
            except Exception:
                return payload
    try:
        payload = await refresh_license()
    except Exception as exc:
        if payload and allow_offline:
            ok, _ = lease_is_usable(payload, feature)
            if ok:
                return payload
        raise LicenseError(str(exc)) from exc
    ok, reason = lease_is_usable(payload, feature)
    if not ok:
        raise LicenseError(reason)
    return payload


def require_license_sync(feature: str | None = None) -> dict[str, Any]:
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(require_license(feature))
    raise RuntimeError("Синхронную проверку лицензии нельзя запускать внутри активного цикла событий")


async def deactivate_installation() -> None:
    state = _load_json(settings.license_installation_file)
    iid = state.get("installation_id")
    if not iid:
        return
    req = _signed_device_request({"installation_id": iid})
    async with httpx.AsyncClient(timeout=settings.license_request_timeout) as client:
        r = await client.post(f"{settings.license_server_url}/v1/license/deactivate", json=req)
        if r.status_code >= 400:
            raise LicenseError(_server_error(r))
    settings.license_lease_cache.unlink(missing_ok=True)
    settings.license_installation_file.unlink(missing_ok=True)


def license_summary() -> str:
    p = current_lease_payload()
    if not p:
        return "Не активировано"
    plan = {
        "test": "Тестовый",
        "trial": "Пробный",
        "pro": "Профессиональный",
        "business": "Бизнес",
        "enterprise": "Корпоративный",
        "internal": "Внутренний",
    }.get(str(p.get("plan") or "").lower(), str(p.get("plan") or "Не указан"))
    return f"Тариф «{plan}» · до {p.get('subscription_expires_at','?')} · устройство {p.get('installation_id','')[:8]}"
