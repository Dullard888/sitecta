from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from dataclasses import asdict

from .base import DiscoveryQuery, LeadCandidate


class ManualSource:
    name = "manual"

    def __init__(self, candidates: Iterable[LeadCandidate | dict]):
        self.candidates = [c if isinstance(c, LeadCandidate) else LeadCandidate(provider=self.name, **c) for c in candidates]

    def is_available(self) -> bool:
        return bool(self.candidates)

    async def discover(self, query: DiscoveryQuery) -> AsyncIterator[LeadCandidate]:
        for index, candidate in enumerate(self.candidates[:query.limit]):
            data = asdict(candidate)
            data["provider"] = self.name
            if not data.get("provider_id"):
                data["provider_id"] = f"manual-{index + 1}"
            yield LeadCandidate(**data)
