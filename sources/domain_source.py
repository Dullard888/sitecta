from __future__ import annotations

from collections.abc import AsyncIterator, Iterable

from enrichment.normalizer import DomainNormalizer
from .base import DiscoveryQuery, LeadCandidate


class DomainSource:
    name = "domain"

    def __init__(self, domains: Iterable[str]):
        self.domains = list(domains)

    def is_available(self) -> bool:
        return bool(self.domains)

    async def discover(self, query: DiscoveryQuery) -> AsyncIterator[LeadCandidate]:
        seen: set[str] = set()
        for raw in self.domains:
            normalized = DomainNormalizer.normalize(raw)
            if not normalized or normalized.ascii_domain in seen:
                continue
            seen.add(normalized.ascii_domain)
            yield LeadCandidate(
                name=normalized.unicode_domain,
                provider=self.name,
                provider_id=normalized.ascii_domain,
                website=normalized.normalized_url,
                source_payload={"raw": raw},
            )
            if len(seen) >= query.limit:
                break
