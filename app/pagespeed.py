from __future__ import annotations

import httpx
from .config import settings

ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


def enabled() -> bool:
    return settings.pagespeed_enabled


async def inspect(client: httpx.AsyncClient, url: str) -> dict:
    params: list[tuple[str, str]] = [
        ("url", url),
        ("strategy", "mobile"),
        ("category", "performance"),
        ("category", "accessibility"),
        ("category", "best-practices"),
        ("category", "seo"),
    ]
    if settings.pagespeed_api_key:
        params.append(("key", settings.pagespeed_api_key))
    r = await client.get(ENDPOINT, params=params, timeout=45)
    r.raise_for_status()
    data = r.json()
    cats = data.get("lighthouseResult", {}).get("categories", {})

    def val(name: str):
        score = cats.get(name, {}).get("score")
        return round(float(score) * 100) if isinstance(score, (int, float)) else None

    return {
        "performance": val("performance"),
        "accessibility": val("accessibility"),
        "best_practices": val("best-practices"),
        "seo": val("seo"),
    }
