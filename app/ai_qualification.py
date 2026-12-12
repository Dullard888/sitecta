from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from .config import settings


def enabled() -> bool:
    return bool(settings.ai_qualification_enabled and settings.openai_api_key)


def _parse_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise ValueError("ИИ-квалификация не вернула данные в формате JSON")
        return json.loads(m.group(0))


def qualify(lead: dict[str, Any], screenshot: str | None = None) -> dict[str, Any]:
    """Expensive final-stage qualification for already promising business leads.

    It is deliberately not used to discover candidates. The cheap deterministic
    pipeline remains authoritative and AI only refines the top slice.
    """
    if not enabled():
        return {}
    from openai import OpenAI

    context = {
        "domain": lead.get("domain"),
        "company": lead.get("company"),
        "title": lead.get("title"),
        "niche": lead.get("niche"),
        "city": lead.get("city"),
        "need": lead.get("need_score", lead.get("design_score")),
        "money": lead.get("money_score", lead.get("business_score")),
        "contact": lead.get("contact_score"),
        "alive": lead.get("alive_score"),
        "phones": (lead.get("phones") or [])[:3],
        "emails": (lead.get("emails") or [])[:3],
        "reasons": (lead.get("reasons") or [])[:16],
    }
    prompt = f"""
Ты финально квалифицируешь лид для веб-студии. Нельзя придумывать оборот, бюджет, размер компании или
другие факты, которых нет во входных данных/скриншоте. Оцени именно практичность холодного ручного
обзвона: есть ли действующий бизнес, заметная проблема сайта, понятный повод предложить редизайн и
реальный контакт.

Данные:
{json.dumps(context, ensure_ascii=False)}

Верни ТОЛЬКО JSON:
{{
  "qualification_score": 0,
  "confidence": 0,
  "verdict": "strong|medium|weak",
  "why_now": ["до 120 символов"],
  "call_angle": "одно конкретное предложение для первого звонка, до 220 символов",
  "service": "какую услугу логично предложить: редизайн/новый сайт/мобильная адаптация/техническое обновление"
}}
Баллы 0..100. Не обещай рост продаж как факт.
""".strip()
    content: list[dict[str, Any]] = [{"type": "input_text", "text": prompt}]
    if screenshot and Path(screenshot).exists():
        b64 = base64.b64encode(Path(screenshot).read_bytes()).decode("ascii")
        content.append({"type": "input_image", "image_url": f"data:image/png;base64,{b64}", "detail": "low"})
    client = OpenAI(api_key=settings.openai_api_key)
    response = client.responses.create(
        model=settings.openai_vision_model,
        input=[{"role": "user", "content": content}],
    )
    data = _parse_json(response.output_text)
    clamp = lambda x: max(0, min(100, int(x or 0)))
    verdict = str(data.get("verdict") or "medium").lower()
    if verdict not in {"strong", "medium", "weak"}:
        verdict = "medium"
    return {
        "qualification_score": clamp(data.get("qualification_score")),
        "qualification_confidence": clamp(data.get("confidence")),
        "qualification_verdict": verdict,
        "why_now": [str(x)[:160] for x in (data.get("why_now") or [])[:5]],
        "call_angle": str(data.get("call_angle") or "")[:260],
        "suggested_service": str(data.get("service") or "")[:140],
    }
