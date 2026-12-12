from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class IntelligenceProvider(Protocol):
    name: str

    def recommend(self, context: dict[str, Any]) -> list[dict[str, Any]]: ...


class RuleBasedIntelligenceProvider:
    name = "rules"

    def recommend(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        from .recommendations import RecommendationEngine
        return [x.as_dict() for x in RecommendationEngine().from_context(context)]


@dataclass
class StubIntelligenceProvider:
    responses: list[dict[str, Any]]
    name: str = "stub"

    def recommend(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        return list(self.responses)


class OptionalLLMIntelligenceProvider:
    """Explicit opt-in boundary. Rule-based output remains the safe fallback."""

    name = "llm"

    def __init__(self, api_key: str = ""):
        self.api_key = api_key

    def recommend(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        # Network AI is intentionally not implicit in analysis jobs. A deployment
        # may implement this interface while preserving the same evidence payload.
        return RuleBasedIntelligenceProvider().recommend(context)
