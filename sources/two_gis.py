from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.config import settings
from .base import DiscoveryQuery, LeadCandidate
from .http import request_json


def _contacts(item: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    phones: list[str] = []
    emails: list[str] = []
    websites: list[str] = []
    for group in item.get("contact_groups") or []:
        for contact in group.get("contacts") or []:
            kind = str(contact.get("type") or "").lower()
            value = str(contact.get("value") or contact.get("text") or contact.get("url") or "").strip()
            if not value:
                continue
            if kind in {"phone", "fax"}:
                phones.append(value)
            elif kind in {"email", "mail"}:
                emails.append(value)
            elif kind in {"website", "site"}:
                websites.append(value)
    return list(dict.fromkeys(phones)), list(dict.fromkeys(emails)), list(dict.fromkeys(websites))


def parse_2gis_item(item: dict[str, Any]) -> LeadCandidate:
    phones, emails, websites = _contacts(item)
    point = item.get("point") or {}
    reviews = item.get("reviews") or {}
    rubrics = item.get("rubrics") or []
    categories = [str(r.get("name") or "").strip() for r in rubrics if r.get("name")]
    website = str(item.get("website") or (websites[0] if websites else ""))
    # Persist provider evidence without review bodies. Rating and aggregate count
    # are sufficient for scoring and comply with the product data policy.
    safe_payload = {k: v for k, v in item.items() if k != "reviews"}
    safe_payload["reviews"] = {
        "rating": reviews.get("rating"),
        "review_count": reviews.get("review_count") or reviews.get("count") or 0,
    }
    return LeadCandidate(
        name=str(item.get("name") or item.get("full_name") or "Без названия").strip(),
        provider="2gis",
        provider_id=str(item.get("id") or ""),
        website=website,
        phones=phones,
        emails=emails,
        address=str(item.get("full_address_name") or item.get("address_name") or "").strip(),
        city=str(item.get("city_name") or "").strip(),
        latitude=float(point["lat"]) if point.get("lat") is not None else None,
        longitude=float(point["lon"]) if point.get("lon") is not None else None,
        rating=float(reviews["rating"]) if reviews.get("rating") is not None else None,
        review_count=int(reviews.get("review_count") or reviews.get("count") or 0),
        categories=categories,
        source_url=str(item.get("link") or item.get("url") or ""),
        source_payload=safe_payload,
    )


class TwoGISSource:
    name = "2gis"
    endpoint = "https://catalog.api.2gis.com/3.0/items"

    def __init__(self, *, api_key: str | None = None, client: httpx.AsyncClient | None = None):
        self.api_key = settings.dgis_api_key if api_key is None else api_key
        self.client = client

    def is_available(self) -> bool:
        return bool(settings.dgis_enabled and self.api_key)

    async def discover(self, query: DiscoveryQuery) -> AsyncIterator[LeadCandidate]:
        if not self.is_available():
            return
        produced = 0
        page_size = min(50, max(1, settings.dgis_page_size))
        max_pages = min(settings.dgis_max_pages, max(1, (query.limit + page_size - 1) // page_size))
        for page in range(1, max_pages + 1):
            params = {
                "q": " ".join(x for x in (query.niche, query.geography) if x).strip(),
                "key": self.api_key,
                "locale": query.locale or settings.dgis_locale,
                "page": page,
                "page_size": page_size,
                "fields": "items.point,items.contact_groups,items.reviews,items.rubrics,items.full_address_name",
            }
            payload = await request_json(
                provider=self.name, url=self.endpoint, params=params,
                timeout=settings.dgis_timeout, ttl_hours=settings.api_cache_ttl_hours,
                client=self.client,
            )
            items = (payload.get("result") or {}).get("items") or payload.get("items") or []
            if not items:
                break
            for item in items:
                if not isinstance(item, dict):
                    continue
                candidate = parse_2gis_item(item)
                if query.niche:
                    candidate.categories = [query.niche, *[x for x in candidate.categories if x.casefold() != query.niche.casefold()]]
                    candidate.source_payload["discovery_query"] = {"niche": query.niche, "geography": query.geography}
                yield candidate
                produced += 1
                if produced >= query.limit:
                    return

    async def get_reviews(self, provider_id: str) -> list[dict[str, Any]]:
        # The product intentionally does not ingest review texts.
        return []
