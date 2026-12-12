from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any, Mapping

from audit.models import AuditResult
from .db import connect, get_lead, json_value
from .recommendations import RecommendationEngine


@dataclass(frozen=True)
class OpportunityScore:
    total: int
    business_activity: int
    conversion_gap: int
    reachability: int
    demo_potential: int
    commercial_potential: int
    confidence: int
    explanation: list[str]


def _clamp(value: float) -> int:
    return max(0, min(100, round(value)))


class OpportunityScorer:
    def calculate(self, lead: Mapping[str, Any], audit: AuditResult) -> OpportunityScore:
        phones = json_value(lead, "phones_json", [])
        emails = json_value(lead, "emails_json", [])
        messengers = sum((json_value(lead, k, []) for k in ("telegram_json", "vk_json", "max_json")), [])
        rating = float(lead.get("rating") or 0)
        reviews = int(lead.get("review_count") or 0)
        alive = int(lead.get("alive_score") or 0)
        business = int(lead.get("business_score") or 0)
        money = int(lead.get("money_score") or 0)
        business_activity = _clamp(max(alive, business * .65) + min(18, reviews / 5) + (7 if rating >= 4 else 0))
        conversion_gap = _clamp(sum(g.severity * g.confidence for g in audit.gaps[:4]) / max(1, min(4, len(audit.gaps)))) if audit.gaps else 10
        reachability = _clamp((65 if phones else 0) + (18 if emails else 0) + (12 if messengers else 0) + (5 if lead.get("address") else 0))
        has_site = str(lead.get("website_status") or "has_website") == "has_website"
        demo_potential = _clamp(88 if not has_site else 35 + conversion_gap * .55)
        commercial_potential = _clamp(max(money, business * .8) + (8 if reviews >= 10 else 0))
        evidence_count = len(audit.findings) + len(phones) + len(emails) + (1 if lead.get("address") else 0) + (1 if lead.get("rating") is not None else 0)
        confidence = _clamp(35 + evidence_count * 7 + (12 if has_site else 0))
        total = _clamp(
            business_activity * .18 + conversion_gap * .25 + reachability * .17 +
            demo_potential * .17 + commercial_potential * .15 + confidence * .08
        )
        strongest = audit.strongest_gap
        explanation = [
            f"Главный разрыв: {strongest.title} ({strongest.severity}/100)." if strongest else "Критичные разрывы не подтверждены.",
            f"Доступность контакта: {reachability}/100.",
            f"Потенциал демонстрации: {demo_potential}/100.",
            f"Уверенность оценки: {confidence}/100; использованы только сохранённые факты.",
        ]
        return OpportunityScore(total, business_activity, conversion_gap, reachability, demo_potential, commercial_potential, confidence, explanation)

    def persist(self, domain_or_id: str | int, audit_run_id: int, audit: AuditResult) -> OpportunityScore:
        con = connect()
        try:
            row = get_lead(con, domain_or_id)
            if not row:
                raise ValueError("Лид не найден")
            score = self.calculate(dict(row), audit)
            domain = str(row["domain"])
            con.execute(
                """INSERT INTO opportunity_scores(
                       lead_domain,audit_run_id,total,business_activity,conversion_gap,reachability,
                       demo_potential,commercial_potential,confidence,explanation_json
                   ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (domain, audit_run_id, score.total, score.business_activity, score.conversion_gap,
                 score.reachability, score.demo_potential, score.commercial_potential,
                 score.confidence, json.dumps(score.explanation, ensure_ascii=False)),
            )
            strongest = audit.strongest_gap
            status = "HOT" if score.total >= 75 else ("FIT" if score.total >= 50 else "ANALYZED")
            from .ui_service import normalize_status
            current = normalize_status(str(row['status']))
            if current not in {'NEW','ANALYZED','FIT','HOT'}:
                status = str(row['status'])
            con.execute(
                """UPDATE leads SET opportunity_score=?,opportunity_subscores_json=?,opportunity_confidence=?,
                   strongest_gap=?,demo_readiness=?,status=?,rank_score=?,lead_score=?,need_score=?,
                   money_score=?,contact_score=?,alive_score=?,business_score=? WHERE domain=?""",
                (score.total, json.dumps(asdict(score), ensure_ascii=False), score.confidence,
                 strongest.title if strongest else None, score.demo_potential, status,
                 score.total, score.total, score.conversion_gap, score.commercial_potential,
                 score.reachability, score.business_activity, score.business_activity, domain),
            )
            context = {"gaps": [asdict(x) for x in audit.gaps]}
            for rec in RecommendationEngine().from_context(context):
                con.execute(
                    """INSERT INTO recommendations(lead_domain,audit_run_id,priority,title,rationale,action,evidence_json)
                       VALUES(?,?,?,?,?,?,?)""",
                    (domain, audit_run_id, rec.priority, rec.title, rec.rationale, rec.action,
                     json.dumps(rec.evidence, ensure_ascii=False)),
                )
            con.commit()
            return score
        finally:
            con.close()
