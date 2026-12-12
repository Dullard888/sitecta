from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Mapping

from app.db import connect, get_lead, json_value
from .models import AuditFinding, AuditResult, SalesGap, SalesGapType


def _bool(features: dict[str, Any], key: str) -> bool:
    return bool(features.get(key))


class AuditService:
    """Build a conservative sales audit from observed, persisted facts only."""

    version = "2.0"

    def evaluate(self, lead: Mapping[str, Any]) -> AuditResult:
        domain = str(lead.get("domain") or "")
        source_url = str(lead.get("final_url") or "")
        features = json_value(lead, "features_json", {})
        phones = json_value(lead, "phones_json", [])
        emails = json_value(lead, "emails_json", [])
        messengers = sum((json_value(lead, key, []) for key in ("telegram_json", "vk_json", "max_json")), [])
        has_website = str(lead.get("website_status") or "has_website") == "has_website" and bool(source_url)
        findings: list[AuditFinding] = []
        gaps: list[SalesGap] = []

        def finding(category: str, code: str, severity: str, title: str, evidence: str, confidence: float = 1.0):
            findings.append(AuditFinding(category, code, severity, title, evidence, source_url, confidence))

        def gap(kind: SalesGapType, severity: int, title: str, evidence: str, impact: str, confidence: float = 1.0):
            gaps.append(SalesGap(kind, max(0, min(100, severity)), title, evidence, impact, confidence))

        if not has_website and str(lead.get('website_status')) == 'no_website':
            ev = "У организации не указан подтверждённый сайт ни в одном подключённом источнике."
            finding("contactability", "website_absent", "high", "Нет собственного сайта", ev)
            gap(SalesGapType.NO_WEBSITE, 96, "Нет собственного сайта", ev,
                "Клиентам сложнее изучить предложение и оставить обращение вне каталога или соцсети.")
            gap(SalesGapType.NO_CONVERSION_PATH, 88, "Нет собственного пути к заявке", ev,
                "Бизнес не контролирует страницу, форму и аналитику обращения.")
        elif has_website and (features or lead.get('http_status')):
            if _bool(features, "http_only"):
                ev = f"Проверенный адрес открывается по HTTP: {source_url}."
                finding("technical", "http_only", "high", "Соединение без HTTPS", ev)
            if features.get("has_viewport") is False:
                ev = "В HTML не найден meta viewport."
                finding("technical", "missing_viewport", "high", "Не подтверждена мобильная адаптация", ev)
                gap(SalesGapType.POOR_MOBILE, 82, "Слабая мобильная адаптация", ev,
                    "Часть посетителей с телефона может увидеть неудобный масштаб или широкую вёрстку.")
            if _bool(features, "horizontal_overflow"):
                ev = "Во время мобильного рендера обнаружен горизонтальный скролл."
                finding("technical", "mobile_overflow", "high", "Горизонтальный скролл на телефоне", ev)
                gap(SalesGapType.POOR_MOBILE, 90, "Контент не помещается на телефоне", ev,
                    "Горизонтальная прокрутка мешает быстро понять предложение и нажать целевую кнопку.")
            tiny = float(features.get("tiny_text_ratio") or 0)
            if tiny > 0.22:
                ev = f"Доля слишком мелкого текста в мобильном рендере: {tiny:.0%}."
                finding("technical", "tiny_mobile_text", "medium", "Мелкий текст на телефоне", ev)
            perf = lead.get("pagespeed_performance")
            if isinstance(perf, (int, float)) and perf < 60:
                ev = f"Последняя измеренная оценка Lighthouse Performance: {int(perf)}/100."
                finding("technical", "slow_pagespeed", "high" if perf < 40 else "medium", "Слабая скорость загрузки", ev)
                gap(SalesGapType.SLOW_SITE, 85 if perf < 40 else 68, "Сайт загружается медленно", ev,
                    "Медленная загрузка повышает риск ухода до просмотра предложения.")

            if features.get("has_cta") is False:
                ev = "В проанализированном тексте не найдено явного призыва оставить заявку, позвонить или записаться."
                finding("conversion", "cta_missing", "high", "Не найден явный следующий шаг", ev, 0.85)
                gap(SalesGapType.WEAK_CTA, 78, "Слабый призыв к действию", ev,
                    "Посетителю приходится самостоятельно догадываться, как перейти к обращению.", 0.85)
            if features.get('contact_page_count') == 0:
                ev = "Сканер не обнаружил отдельную страницу контактов среди проверенных ссылок."
                finding("contactability", "contact_page_missing", "medium", "Контакты не выделены отдельной страницей", ev, 0.8)
            if not str(lead.get("h1") or "").strip():
                ev = "На проанализированной странице не найден заголовок H1."
                finding("conversion", "h1_missing", "medium", "Не найден основной заголовок", ev)
                gap(SalesGapType.WEAK_FIRST_SCREEN, 64, "Первый экран не формулирует главное", ev,
                    "Без заметного заголовка посетителю сложнее быстро понять предмет предложения.")
            if not str(lead.get("description") or "").strip() and not str(lead.get("h1") or "").strip():
                ev = "Не найдены ни H1, ни содержательное meta description."
                gap(SalesGapType.NO_CLEAR_OFFER, 72, "Не подтверждено ясное предложение", ev,
                    "Ценность и специализация бизнеса могут быть неочевидны при первом просмотре.", 0.85)
            if features.get('has_legal_entity') is False and features.get('has_address') is False:
                ev = "В анализируемом тексте не найдены признаки юрлица и физического адреса."
                finding("trust", "trust_details_missing", "medium", "Мало проверяемых реквизитов доверия", ev, 0.8)
                gap(SalesGapType.WEAK_TRUST, 58, "Недостаточно элементов доверия", ev,
                    "Новому клиенту сложнее проверить компанию перед обращением.", 0.8)
            if features.get('recent_activity') is False:
                ev = "На проверенной странице не найден надёжный сигнал свежей публикации или даты."
                finding("activity", "freshness_unconfirmed", "low", "Свежая активность не подтверждена", ev, 0.65)

        else:
            finding('technical','website_unconfirmed','info','Данных о сайте недостаточно','Наличие сайта и его состояние нужно проверить. Аудит не подтверждает отсутствие сайта.',0.4)

        if not phones and not emails and not messengers:
            ev = "Не найден телефон, email или поддерживаемый мессенджер."
            finding("contactability", "contacts_missing", "high", "Нет прямого канала связи", ev)
            gap(SalesGapType.HARD_TO_CONTACT, 92, "С бизнесом трудно связаться", ev,
                "Потенциальному клиенту недоступен очевидный прямой канал обращения.")
        elif not phones:
            ev = "Телефон не найден; доступны только другие каналы связи."
            finding("contactability", "phone_missing", "medium", "Нет подтверждённого телефона", ev)
            gap(SalesGapType.HARD_TO_CONTACT, 48, "Нет прямого телефонного контакта", ev,
                "Часть клиентов предпочитает быстро позвонить, особенно перед покупкой услуги.")

        evidence = {
            "domain": domain,
            "source_url": source_url,
            "website_status": "есть сайт" if has_website else "нет сайта",
            "phones": len(phones), "emails": len(emails), "messengers": len(messengers),
            "rating": lead.get("rating"), "review_count": lead.get("review_count"),
            "features": features,
        }
        return AuditResult(findings, gaps, evidence)

    def run(self, domain_or_id: str | int, campaign_id: int | None = None) -> tuple[int, AuditResult]:
        con = connect()
        try:
            row = get_lead(con, domain_or_id)
            if not row:
                raise ValueError("Лид не найден")
            domain = str(row["domain"])
            cur = con.execute(
                "INSERT INTO audit_runs(lead_domain,campaign_id,audit_version,status) VALUES(?,?,?,'running')",
                (domain, campaign_id, self.version),
            )
            run_id = int(cur.lastrowid)
            try:
                result = self.evaluate(dict(row))
                for item in result.findings:
                    con.execute(
                        """INSERT INTO audit_findings(audit_run_id,category,code,severity,title,evidence,source_url,confidence)
                           VALUES(?,?,?,?,?,?,?,?)""",
                        (run_id, item.category, item.code, item.severity, item.title, item.evidence, item.source_url, item.confidence),
                    )
                for item in result.gaps:
                    con.execute(
                        """INSERT INTO sales_gaps(audit_run_id,lead_domain,gap_type,severity,title,evidence,impact,confidence)
                           VALUES(?,?,?,?,?,?,?,?)""",
                        (run_id, domain, item.gap_type.value, item.severity, item.title, item.evidence, item.impact, item.confidence),
                    )
                con.execute(
                    "UPDATE audit_runs SET status='completed',finished_at=?,evidence_json=? WHERE id=?",
                    (datetime.now(timezone.utc).isoformat(), json.dumps(result.evidence, ensure_ascii=False), run_id),
                )
                con.commit()
                return run_id, result
            except Exception as exc:
                con.execute(
                    "UPDATE audit_runs SET status='failed',finished_at=?,error=? WHERE id=?",
                    (datetime.now(timezone.utc).isoformat(), str(exc), run_id),
                )
                con.commit()
                raise
        finally:
            con.close()
