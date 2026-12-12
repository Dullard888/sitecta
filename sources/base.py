from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Protocol, runtime_checkable


class SourceError(RuntimeError):
    """A recoverable discovery-provider error suitable for the job log."""


@dataclass(frozen=True)
class DiscoveryQuery:
    niche: str
    geography: str = ""
    limit: int = 100
    campaign_id: int | None = None
    locale: str = "ru_RU"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class LeadCandidate:
    name: str
    provider: str
    provider_id: str = ""
    website: str = ""
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    telegram: list[str] = field(default_factory=list)
    max_messenger: list[str] = field(default_factory=list)
    address: str = ""
    city: str = ""
    region: str = ""
    latitude: float | None = None
    longitude: float | None = None
    rating: float | None = None
    review_count: int | None = None
    categories: list[str] = field(default_factory=list)
    source_url: str = ""
    source_payload: dict[str, Any] = field(default_factory=dict)

    @property
    def has_website(self) -> bool:
        return bool(self.website.strip())


@runtime_checkable
class LeadSource(Protocol):
    name: str

    def is_available(self) -> bool: ...

    async def discover(self, query: DiscoveryQuery) -> AsyncIterator[LeadCandidate]: ...

    async def get_reviews(self, provider_id: str) -> list[dict[str, Any]]:
        """Review texts are intentionally unsupported by default."""
        return []
