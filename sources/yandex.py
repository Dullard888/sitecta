from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.config import settings
from .base import DiscoveryQuery, LeadCandidate
from .http import request_json


def parse_yandex_feature(feature: dict[str, Any]) -> LeadCandidate:
    props = feature.get("properties") or {}
    meta = props.get("CompanyMetaData") or props.get("companyMetaData") or {}
    geometry = feature.get("geometry") or {}
    coords = geometry.get("coordinates") or [None, None]
    phones = [str(x.get("formatted") or x.get("value") or "") for x in meta.get("Phones") or meta.get("phones") or []]
    categories = [str(x.get("name") or x) for x in meta.get("Categories") or meta.get("categories") or []]
    links = meta.get("Links") or meta.get("links") or []
    websites = [str(x.get("href") or x.get("url") or "") for x in links if str(x.get("type") or "").lower() in {"website", "site", ""}]
    rating = meta.get("rating") if meta.get("rating") is not None else props.get("rating")
    reviews = meta.get("Reviews") or meta.get("reviews") or {}
    safe_feature = {k: v for k, v in feature.items() if k != "properties"}
    safe_meta = {k: v for k, v in meta.items() if str(k).casefold() not in {"reviews", "reviewtexts", "comments"}}
    safe_meta["Reviews"] = {"count": reviews.get("count") or meta.get("reviewCount") or 0}
    safe_props = {k: v for k, v in props.items() if k not in {"CompanyMetaData", "companyMetaData"}}
    safe_props["CompanyMetaData"] = safe_meta
    safe_feature["properties"] = safe_props
    return LeadCandidate(
        name=str(meta.get("name") or props.get("name") or "Без названия").strip(),
        provider="yandex",
        provider_id=str(meta.get("id") or feature.get("id") or ""),
        website=next((x for x in websites if x), ""),
        phones=[x for x in phones if x],
        address=str(meta.get("address") or props.get("description") or "").strip(),
        latitude=float(coords[1]) if len(coords) > 1 and coords[1] is not None else None,
        longitude=float(coords[0]) if coords and coords[0] is not None else None,
        rating=float(rating) if rating not in (None, "") else None,
        review_count=int(reviews.get("count") or meta.get("reviewCount") or 0),
        categories=categories,
        source_url=str(meta.get("url") or props.get("url") or ""),
        source_payload=safe_feature,
    )


class YandexOrganizationSource:
    name = "yandex"
    endpoint = "https://search-maps.yandex.ru/v1/"

    def __init__(self, *, api_key: str | None = None, client: httpx.AsyncClient | None = None):
        self.api_key = settings.yandex_org_api_key if api_key is None else api_key
        self.client = client

    def is_available(self) -> bool:
        return bool(settings.yandex_org_enabled and self.api_key)

    async def discover(self, query: DiscoveryQuery) -> AsyncIterator[LeadCandidate]:
        if not self.is_available():
            return
        params = {
            "text": " ".join(x for x in (query.niche, query.geography) if x).strip(),
            "type": "biz",
            "lang": (query.locale or "ru_RU").replace("_", "-"),
            "results": min(500, max(1, query.limit)),
            "apikey": self.api_key,
        }
        payload = await request_json(
            provider=self.name, url=self.endpoint, params=params,
            timeout=settings.yandex_org_timeout, ttl_hours=settings.api_cache_ttl_hours,
            client=self.client,
        )
        for feature in (payload.get("features") or [])[:query.limit]:
            if isinstance(feature, dict):
                candidate = parse_yandex_feature(feature)
                if query.niche:
                    candidate.categories = [query.niche, *[x for x in candidate.categories if x.casefold() != query.niche.casefold()]]
                    candidate.source_payload["discovery_query"] = {"niche": query.niche, "geography": query.geography}
                yield candidate

    async def get_reviews(self, provider_id: str) -> list[dict[str, Any]]:
        return []
