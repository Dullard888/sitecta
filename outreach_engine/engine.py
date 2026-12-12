from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from app.config import settings
from app.db import connect, json_value

ANGLES = ("audit", "demo", "conversion", "convenience", "automation")
CHANNELS = ("telegram", "max", "email")


@dataclass(frozen=True)
class Draft:
    channel: str
    angle: str
    subject: str
    body: str
    evidence: list[str]
    variant_score: int
    dedupe_key: str


def _company(lead: Mapping[str, Any]) -> str:
    return str(lead.get("company") or lead.get("title") or lead.get("domain") or "компания").strip()


def _known_evidence(lead: Mapping[str, Any], gaps: list[dict[str, Any]]) -> list[str]:
    out = [str(g.get("evidence") or "").strip() for g in gaps if str(g.get("evidence") or "").strip()]
    if not out:
        out = [str(x).strip() for x in json_value(lead, "reasons_json", []) if str(x).strip()]
    return list(dict.fromkeys(out))[:4]


class OutreachEngine:
    def generate(self, lead: Mapping[str, Any], *, gaps: list[dict[str, Any]] | None = None,
                 channel: str = "telegram", count: int = 3, cta: str | None = None) -> list[Draft]:
        if channel not in CHANNELS:
            raise ValueError(f"Неподдерживаемый канал: {channel}")
        company = _company(lead)
        evidence = _known_evidence(lead, gaps or [])
        cta = (cta or settings.outreach_default_cta).strip()
        identity = str(lead.get("domain") or company)
        start = int(hashlib.sha256((identity + channel).encode()).hexdigest()[:8], 16) % len(ANGLES)
        result: list[Draft] = []
        for index in range(max(1, min(5, count))):
            angle = ANGLES[(start + index) % len(ANGLES)]
            subject, body = self._compose(channel, angle, company, identity, evidence, cta, index)
            key = hashlib.sha256(re.sub(r"\s+", " ", body.casefold()).strip().encode("utf-8")).hexdigest()[:24]
            score = self._score(channel, body, company, evidence, cta)
            result.append(Draft(channel, angle, subject, body, evidence[:2], score, key))
        unique = {x.dedupe_key: x for x in result}
        return sorted(unique.values(), key=lambda x: x.variant_score, reverse=True)

    @staticmethod
    def _compose(channel: str, angle: str, company: str, identity: str, evidence: list[str], cta: str, variant: int) -> tuple[str, str]:
        fact = evidence[variant % len(evidence)] if evidence else ''
        intro = {
            "audit": f"Посмотрел, как {company} представлен в интернете.",
            "demo": f"Могу подготовить идею демонстрационной страницы для {company}.",
            "conversion": f"Разобрал путь посетителя до обращения у {company}.",
            "convenience": f"Проверил, насколько быстро клиент может понять предложение {company} и связаться.",
            "automation": f"Посмотрел, где на странице {company} можно сократить ручные шаги перед обращением.",
        }[angle]
        observation = f"По сохранённым данным: {fact.rstrip('.')} .".replace(" .", ".") if evidence else 'Пока не делаю выводов о вашем сайте — сначала нужно проверить актуальные данные.'
        if not evidence:
            intro = f'Пишу с предложением для {company}.'
        elif angle != 'demo':
            intro = f'Есть наблюдение о {company} и идея по теме: '+{'audit':'структура страницы','conversion':'путь до обращения','convenience':'удобство контакта','automation':'первый запрос клиента'}[angle]+'.'
        if channel == "email":
            subjects = {
                "audit": f"Короткий разбор представления {company}",
                "demo": f"Демонстрация новой страницы для {company}",
                "conversion": f"Идея по пути клиента для {company}",
                "convenience": f"Как упростить обращение в {company}",
                "automation": f"Идея автоматизации первого обращения — {company}",
            }
            body = f"Здравствуйте!\n\n{intro}\n{observation}\n\nМогу показать короткий вариант без обязательств и пояснить, какие данные использовал. {cta}"
            return subjects[angle], body
        if channel == "max":
            return "", f"Здравствуйте! {intro} {observation} Могу предложить наглядный вариант. {cta}"
        return "", f"Здравствуйте! {intro}\n\n{observation}\n\n{cta}"

    @staticmethod
    def _score(channel: str, body: str, company: str, evidence: list[str], cta: str) -> int:
        score = 25
        if company.casefold() in body.casefold(): score += 20
        if evidence and any(x.rstrip(".") in body for x in evidence): score += 30
        if cta in body: score += 15
        limit = 700 if channel == "email" else 420
        if len(body) <= limit: score += 10
        return min(100, score)

    def persist(self, domain: str, drafts: list[Draft]) -> list[int]:
        con = connect()
        ids: list[int] = []
        try:
            for draft in drafts:
                con.execute(
                    """INSERT OR IGNORE INTO outreach_messages(
                           lead_domain,channel,angle,subject,body,evidence_json,variant_score,dedupe_key,status
                       ) VALUES(?,?,?,?,?,?,?,?, 'draft')""",
                    (domain, draft.channel, draft.angle, draft.subject, draft.body,
                     json.dumps(draft.evidence, ensure_ascii=False), draft.variant_score, draft.dedupe_key),
                )
                row = con.execute(
                    "SELECT id FROM outreach_messages WHERE lead_domain=? AND channel=? AND dedupe_key=?",
                    (domain, draft.channel, draft.dedupe_key),
                ).fetchone()
                if row:
                    ids.append(int(row[0]))
            con.commit()
            return ids
        finally:
            con.close()

    def plan_followups(self, domain: str, draft: Draft, message_id: int | None = None) -> list[str]:
        company = domain
        messages = [
            f"Здравствуйте! Возвращаюсь к короткому разбору {company}. Если сейчас неактуально — просто дайте знать.",
            "Закрою тему, чтобы не отвлекать. Если задача станет актуальна, можно будет вернуться к обсуждению.",
        ]
        con = connect()
        try:
            from app.product_service import STOP_STATUSES
            from app.ui_service import normalize_status
            lead = con.execute('SELECT status FROM leads WHERE domain=?',(domain,)).fetchone()
            if not lead or normalize_status(lead['status']) in STOP_STATUSES:
                return []
            if message_id is not None:
                original = con.execute('SELECT lead_domain,channel,status FROM outreach_messages WHERE id=?',(message_id,)).fetchone()
                if not original or original['lead_domain'] != domain or original['channel'] != draft.channel or original['status'] in {'replied','stopped'}:
                    return []
            # Planning again is idempotent; two touches maximum per company.
            if con.execute('SELECT 1 FROM followups WHERE lead_domain=? LIMIT 1',(domain,)).fetchone():
                return []
            now = datetime.now(timezone.utc)
            for index, body in enumerate(messages, 1):
                con.execute(
                    """INSERT INTO followups(lead_domain,outreach_message_id,sequence_no,due_at,channel,body)
                       VALUES(?,?,?,?,?,?)""",
                    (domain, message_id, index, (now + timedelta(days=3 * index)).isoformat(), draft.channel, body),
                )
            con.commit()
        finally:
            con.close()
        return messages


class ObjectionAssistant:
    def answer(self, objection: str, *, demo_available: bool = False) -> str:
        text = str(objection or "").casefold()
        if any(x in text for x in ("дорог", "бюджет", "денег")):
            return "Понимаю. Можно начать не с полной переделки, а с одного подтверждённого узкого места и заранее согласовать объём."
        if any(x in text for x in ("не сейчас", "потом", "некогда")):
            return "Хорошо, не буду торопить. Могу оставить короткий разбор и вернуться в удобный для вас срок."
        if any(x in text for x in ("сами", "свой специалист", "подрядчик")):
            return "Отлично. Тогда разбор можно использовать как независимый список наблюдений для вашей команды — без обязательств."
        if any(x in text for x in ("уже есть", "устраивает", "не нужен")):
            tail = " Могу прислать только демонстрацию, чтобы вы быстро сравнили подход." if demo_available else ""
            return "Понял, навязываться не буду." + tail
        return "Спасибо за ответ. Подскажите, что именно сейчас мешает рассмотреть улучшение — срок, бюджет или отсутствие задачи?"
