from __future__ import annotations

from outreach_engine.engine import ObjectionAssistant, OutreachEngine


def build_call_script(row) -> str:
    lead = dict(row)
    company = str(lead.get("company") or lead.get("title") or lead.get("domain") or "компания")
    evidence = OutreachEngine().generate(lead, channel="telegram", count=1)[0].evidence
    observation = evidence[0] if evidence else "хочу уточнить, актуальна ли сейчас задача по улучшению пути клиента до обращения"
    return (
        f"Здравствуйте. Подскажите, кто у вас отвечает за сайт или входящие обращения в {company}? "
        f"Я предварительно посмотрел доступные данные и отметил: {observation.rstrip('.')}. "
        "Могу показать короткий локальный вариант и пояснить источник каждого наблюдения. "
        "Если вопрос неактуален, я не буду продолжать контакт."
    )


def build_message(row) -> str:
    return OutreachEngine().generate(dict(row), channel="telegram", count=1)[0].body


def build_email(row) -> tuple[str, str]:
    draft = OutreachEngine().generate(dict(row), channel="email", count=1)[0]
    return draft.subject, draft.body


__all__ = ["OutreachEngine", "ObjectionAssistant", "build_call_script", "build_message", "build_email"]
