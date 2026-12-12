from __future__ import annotations

from pathlib import Path

from demos.factory import DemoFactory


def _copy_for(row) -> dict:
    """Небольшой слой совместимости для старых интеграций и шаблонов."""
    niche = str(row.get("niche") or "")
    city = str(row.get("city") or "")
    company = str(row.get("company") or row.get("title") or row.get("domain") or "Компания")
    if niche == "туризм/отели":
        return {
            "headline": "Подберём тур в Таиланд и другие направления",
            "sub": "Варианты поездки, понятный следующий шаг и контакт с турагентством.",
            "primary": "Подобрать тур", "secondary": "Смотреть направления",
            "nav": ["Направления", "Подбор тура", "Контакты"],
            "trust": [], "visual": "Путешествия", "brand": company, "city": city, "niche": niche,
        }
    return {
        "headline": f"{company}: {niche or 'понятное предложение'}"[:78],
        "sub": "Главная информация и короткий путь к обращению.",
        "primary": "Обсудить задачу", "secondary": "Подробнее",
        "nav": ["Услуги", "Контакты"], "trust": [], "visual": niche or "Услуги",
        "brand": company, "city": city, "niche": niche,
    }


async def generate_concept(row) -> Path:
    """Совместимая точка входа рабочего стола для Demo Factory 2.0."""
    factory = DemoFactory()
    artifact = factory.build(dict(row))
    rendered = await factory.render_preview(artifact)
    return rendered.preview_path or rendered.index_path
