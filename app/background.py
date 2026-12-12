from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from .config import settings
from .cloud_pool import prepare_cloud_pool_file
from .scanner import run_scan
from .license_client import require_license


async def run_background_refresh_forever(progress_cb=None):
    """Daily background index refresh. Safe to leave disabled for laptop users."""
    while True:
        now = datetime.now()
        target = now.replace(hour=settings.background_refresh_hour, minute=0, second=0, microsecond=0)
        if target <= now: target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        try:
            await require_license("scanner")
            if settings.pool_provider == "license_cloud":
                path = await prepare_cloud_pool_file(settings.background_refresh_limit, reuse_pending=True)
                await run_scan(path, settings.background_refresh_limit, force=False, progress_cb=progress_cb)
            else:
                import importlib
                cc = importlib.import_module("app.commoncrawl_domains")
                cc.prepare_local_pool(
                    settings.background_refresh_limit,
                    tlds=settings.target_tlds,
                    progress_cb=None,
                )
                await run_scan(settings.domain_pool_file, settings.background_refresh_limit, progress_cb=progress_cb)
        except Exception:
            # The main bot/desktop logger will collect the exception when wrapped by caller.
            continue
