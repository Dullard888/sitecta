from __future__ import annotations

import asyncio
from typing import Any

import httpx

from .base import SourceError
from .cache import cache_get, cache_put, make_cache_key


async def request_json(
    *, provider: str, url: str, params: dict[str, Any], timeout: float,
    ttl_hours: int, client: httpx.AsyncClient | None = None, retries: int = 2,
) -> dict[str, Any]:
    key = make_cache_key(provider, url, params)
    cached = cache_get(key)
    if cached is not None:
        return cached
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=timeout, follow_redirects=True)
    try:
        last_error = ""
        for attempt in range(max(0, retries) + 1):
            try:
                response = await http.get(url, params=params)
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = f"HTTP {response.status_code}"
                    if attempt < retries:
                        await asyncio.sleep(0.35 * (2 ** attempt))
                        continue
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise SourceError(f"{provider}: API вернул неожиданный формат")
                cache_put(key, provider, payload, ttl_hours, response.status_code)
                return payload
            except (httpx.HTTPError, ValueError) as exc:
                last_error = str(exc)
                if attempt < retries:
                    await asyncio.sleep(0.35 * (2 ** attempt))
                    continue
        raise SourceError(f"{provider}: не удалось получить данные ({last_error})")
    finally:
        if owns_client:
            await http.aclose()
