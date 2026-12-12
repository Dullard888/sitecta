from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from .config import settings


def enabled() -> bool:
    return settings.vision_enabled and bool(settings.openai_api_key)


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise ValueError("Распознавание изображения не вернуло данные в формате JSON")
        return json.loads(m.group(0))


def score_screenshot(path: str, domain: str) -> dict:
    if not enabled():
        return {}
    image_path = Path(path)
    if not image_path.exists():
        return {}

    from openai import OpenAI

    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    client = OpenAI(api_key=settings.openai_api_key)
    prompt = f"""
Ты оцениваешь desktop-скриншот российского коммерческого сайта {domain} как лид на редизайн в 2026 году.
Оцени только наблюдаемые признаки: визуальная устарелость, типографика, композиция, старые UI-паттерны,
слабая иерархия, перегруз, низкое доверие, неаккуратные отступы и очевидная необходимость обновления.
Не снижай балл только за минимализм. Не придумывай факты, которых не видно.

Верни ТОЛЬКО JSON:
{{
  "visual_outdated_score": 0,
  "redesign_opportunity": 0,
  "confidence": 0,
  "problems": ["короткая наблюдаемая проблема"]
}}
Все числовые поля должны быть от 0 до 100.
""".strip()

    response = client.responses.create(
        model=settings.openai_vision_model,
        input=[{
            "role": "user",
            "content": [
                {"type": "input_text", "text": prompt},
                {
                    "type": "input_image",
                    "image_url": f"data:image/png;base64,{b64}",
                    "detail": "low",
                },
            ],
        }],
    )
    data = _parse_json(response.output_text)
    clamp = lambda x: max(0, min(100, int(x or 0)))
    return {
        "visual_score": clamp(data.get("visual_outdated_score")),
        "redesign_opportunity": clamp(data.get("redesign_opportunity")),
        "vision_confidence": clamp(data.get("confidence")),
        "vision_problems": [str(x)[:180] for x in data.get("problems", [])[:5]],
    }
