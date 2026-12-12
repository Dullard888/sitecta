from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import httpx

from .config import settings
from .db import connect
from .license_client import current_lease_payload, lease_is_usable


async def run_diagnostics() -> dict:
    if settings.investor_demo:
        con=connect()
        try:ok=con.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        finally:con.close()
        return {'База данных':{'ok':ok,'detail':'Отдельная демонстрационная база; рабочая база не используется.'},'Внешние подключения':{'ok':True,'detail':'Отключены в демонстрационном режиме. Доступность сервисов не проверялась.'}}
    checks: dict[str, dict] = {}
    checks["Python"] = {"ok": sys.version_info >= (3, 11), "detail": f"версия {sys.version.split()[0]}"}
    free = shutil.disk_usage(settings.root).free
    checks["Место на диске"] = {"ok": free > 1_000_000_000, "detail": f"свободно {free // 1024 // 1024} МБ"}
    try:
        con = connect(); con.execute("SELECT 1").fetchone(); con.close()
        checks["База данных"] = {"ok": True, "detail": str(settings.db_path)}
    except Exception as exc:
        checks["База данных"] = {"ok": False, "detail": repr(exc)}
    try:
        from .commoncrawl_domains import count_existing
        pool_count = count_existing(settings.domain_pool_file)
        checks["Пул доменов"] = {
            "ok": pool_count > 0 or settings.pool_provider == "license_cloud",
            "detail": (f"{pool_count:,} доменов · {settings.domain_pool_file}" if settings.pool_provider != "license_cloud" else "серверный защищённый пул"),
        }
    except Exception as exc:
        checks["Пул доменов"] = {"ok": False, "detail": repr(exc)}
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            url = (f"{settings.license_server_url}/health" if settings.pool_provider == "license_cloud" else "https://index.commoncrawl.org/graphinfo.json")
            r = await c.get(url)
            checks["Интернет"] = {"ok": r.status_code < 500, "detail": f"{url} → HTTP {r.status_code}"}
    except Exception as exc:
        checks["Интернет"] = {"ok": False, "detail": repr(exc)}
    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            await browser.close()
        checks["Браузер"] = {"ok": True, "detail": "Chromium запускается"}
    except Exception as exc:
        checks["Браузер"] = {"ok": False, "detail": str(exc).splitlines()[0][:300]}
    if settings.licensing_required:
        payload = current_lease_payload()
        ok, detail = lease_is_usable(payload or {}) if payload else (False, "не активирована")
        checks["Лицензия"] = {"ok": ok, "detail": detail}
    else:
        checks["Лицензия"] = {"ok": True, "detail": "внутренний режим"}
    checks["Telegram"] = {"ok": bool(settings.telegram_bot_token), "detail": "настроен" if settings.telegram_bot_token else "токен не указан"}
    if settings.proxy_urls:
        try:
            from .proxy_pool import ProxyPool
            health = await ProxyPool().healthcheck(); good = sum(1 for ok in health.values() if ok)
            checks["Прокси"] = {"ok": good > 0, "detail": f"работают: {good} из {len(health)}"}
        except Exception as exc:
            checks["Прокси"] = {"ok": False, "detail": repr(exc)}
    else:
        checks["Прокси"] = {"ok": True, "detail": "прямое подключение"}
    return checks


def format_diagnostics(checks: dict) -> str:
    lines = ["🔧 Диагностика"]
    for name, item in checks.items():
        lines.append(f"{'✅' if item['ok'] else '❌'} {name}: {item['detail']}")
    return "\n".join(lines)
