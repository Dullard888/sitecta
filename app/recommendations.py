from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Recommendation:
    priority: int
    title: str
    rationale: str
    action: str
    evidence: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "priority": self.priority, "title": self.title, "rationale": self.rationale,
            "action": self.action, "evidence": self.evidence,
        }


MAP = {
    "no_website": (100, "Запустить собственную посадочную страницу", "Создать управляемый канал заявок вне каталогов и соцсетей."),
    "no_conversion_path": (95, "Собрать короткий путь до обращения", "Показать предложение, доказательства и одно основное действие на одной странице."),
    "poor_mobile": (90, "Перестроить мобильный сценарий", "Убрать горизонтальную прокрутку, увеличить читаемость и закрепить главное действие."),
    "weak_cta": (85, "Сделать следующий шаг явным", "Добавить конкретную кнопку с ожидаемым результатом для клиента."),
    "slow_site": (80, "Ускорить первый экран", "Оптимизировать тяжёлые ресурсы и критический путь загрузки."),
    "weak_first_screen": (76, "Уточнить первый экран", "Сформулировать специализацию, географию и основную выгоду в заголовке."),
    "no_clear_offer": (74, "Сформулировать предложение", "Объяснить кому, что и с каким результатом предлагает компания."),
    "weak_trust": (66, "Усилить доверие проверяемыми фактами", "Вынести реквизиты, адрес, реальные кейсы или подтверждённые оценки."),
    "hard_to_contact": (62, "Упростить контакт", "Показать доступные каналы связи и короткую форму в ключевых местах."),
    "stale_presence": (50, "Показать свежую активность", "Добавить актуальные работы, новости или обновлённые условия."),
}


class RecommendationEngine:
    def from_context(self, context: dict[str, Any]) -> list[Recommendation]:
        gaps = context.get("gaps") or []
        out: list[Recommendation] = []
        for gap in gaps:
            kind = str(gap.get("gap_type") or gap.get("type") or "")
            if kind not in MAP:
                continue
            priority, title, action = MAP[kind]
            evidence = [str(gap.get("evidence") or "").strip()]
            evidence = [x for x in evidence if x]
            out.append(Recommendation(priority, title, str(gap.get("impact") or ""), action, evidence))
        return sorted(out, key=lambda x: x.priority, reverse=True)
