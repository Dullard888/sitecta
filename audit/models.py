from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class SalesGapType(StrEnum):
    NO_WEBSITE = "no_website"
    WEAK_FIRST_SCREEN = "weak_first_screen"
    NO_CLEAR_OFFER = "no_clear_offer"
    WEAK_CTA = "weak_cta"
    POOR_MOBILE = "poor_mobile"
    SLOW_SITE = "slow_site"
    WEAK_TRUST = "weak_trust"
    HARD_TO_CONTACT = "hard_to_contact"
    NO_CONVERSION_PATH = "no_conversion_path"
    STALE_PRESENCE = "stale_presence"


@dataclass(frozen=True)
class AuditFinding:
    category: str
    code: str
    severity: str
    title: str
    evidence: str
    source_url: str = ""
    confidence: float = 1.0


@dataclass(frozen=True)
class SalesGap:
    gap_type: SalesGapType
    severity: int
    title: str
    evidence: str
    impact: str
    confidence: float = 1.0


@dataclass
class AuditResult:
    findings: list[AuditFinding] = field(default_factory=list)
    gaps: list[SalesGap] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def strongest_gap(self) -> SalesGap | None:
        return max(self.gaps, key=lambda x: x.severity, default=None)
