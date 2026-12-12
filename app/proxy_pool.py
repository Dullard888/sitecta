from __future__ import annotations

import asyncio
import time
import httpx
from .config import settings


class ProxyPool:
    def __init__(self, urls: tuple[str, ...] | None = None):
        self.urls = list(urls if urls is not None else settings.proxy_urls)
        self.bad_until: dict[str, float] = {}
        self._idx = 0

    def next(self) -> str | None:
        if not self.urls:
            return None
        now = time.monotonic()
        for _ in range(len(self.urls)):
            url = self.urls[self._idx % len(self.urls)]
            self._idx += 1
            if self.bad_until.get(url, 0) <= now:
                return url
        return None

    def mark_bad(self, url: str) -> None:
        self.bad_until[url] = time.monotonic() + settings.proxy_failure_cooldown_seconds

    async def healthcheck(self) -> dict[str, bool]:
        async def one(proxy: str):
            try:
                async with httpx.AsyncClient(proxy=proxy, timeout=8) as c:
                    r = await c.get(settings.proxy_healthcheck_url)
                    return proxy, r.status_code < 500
            except Exception:
                return proxy, False
        return dict(await asyncio.gather(*(one(x) for x in self.urls)))
