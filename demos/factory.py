from __future__ import annotations

import hashlib
import html
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from app.config import settings
from app.naming import safe_stem
from .design_systems import SYSTEMS, choose, render

ARCHETYPES = tuple(SYSTEMS)
PALETTES = (
    ("#071018", "#F4F8FB", "#61D7C8", "#11222A", "#9DECE2"),
    ("#17120D", "#FFF8ED", "#F4B860", "#2A2118", "#FFD89A"),
    ("#0A1512", "#F4FFF9", "#7DDC8B", "#15291F", "#B7EFC0"),
    ("#171019", "#FFF6FC", "#EA8FC8", "#2A1A2A", "#F6C6E4"),
    ("#0C1420", "#F7FAFF", "#72A7FF", "#182539", "#AEC9FF"),
    ("#1A100D", "#FFF8F3", "#F08A78", "#342019", "#F8B6AA"),
    ("#10161C", "#F7F5EF", "#B1D462", "#202B31", "#D7EBA8"),
    ("#111114", "#FAFAFC", "#B9A7FA", "#24242B", "#D8D0FC"),
)


@dataclass(frozen=True)
class DemoArtifact:
    design_seed: str
    archetype: str
    output_dir: Path
    index_path: Path
    preview_path: Path | None
    zip_path: Path | None
    facts: dict[str, Any]


def _json(value: Any, default: Any) -> Any:
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value or "null") or default
    except Exception:
        return default


def _first(value: Any) -> str:
    items = _json(value, [])
    return str(items[0]) if items else ""


def _profile(lead: Mapping[str, Any]) -> dict[str, Any]:
    rating, reviews = lead.get("rating"), lead.get("review_count")
    return {
        "company": str(lead.get("company") or lead.get("title") or lead.get("domain") or "Компания")[:100],
        "niche": str(lead.get("niche") or "Услуги")[:80],
        "city": str(lead.get("city") or "")[:80],
        "address": str(lead.get("address") or "")[:160],
        "domain": str(lead.get("domain") or ""),
        "phone": _first(lead.get("phones_json")),
        "email": _first(lead.get("emails_json")),
        "rating": float(rating) if rating is not None else None,
        "review_count": int(reviews) if reviews is not None else None,
        "has_website": str(lead.get("website_status") or "has_website") == "has_website",
    }


def _values(items: list[dict[str, Any]] | None, key: str, limit: int) -> list[str]:
    result: list[str] = []
    for item in items or []:
        value = str(item.get(key) or "").strip()
        if value and value not in result:
            result.append(value)
    return result[:limit]


class LocalOnlyDemoPublisher:
    name = "local"

    def publish(self, artifact: DemoArtifact) -> Path:
        if not artifact.index_path.is_file():
            raise ValueError("Локальная демонстрация не найдена")
        return artifact.index_path


class DemoFactory:
    """Deterministic local-only concept generator.

    The page deliberately does not invent prices, years in business, guarantees,
    services or other commercial claims.  It only reuses facts that already exist
    on the lead and presents neutral placeholder structure around them.
    """

    version = "4.1"

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else settings.concepts_dir

    @staticmethod
    def seed_for(lead: Mapping[str, Any]) -> str:
        identity = str(lead.get("normalized_domain") or lead.get("domain") or lead.get("company") or "lead").casefold().strip()
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def build(
        self,
        lead: Mapping[str, Any],
        *,
        gaps: list[dict[str, Any]] | None = None,
        recommendations: list[dict[str, Any]] | None = None,
        export_zip: bool | None = None,
        revision: str = '',
    ) -> DemoArtifact:
        facts = _profile(lead)
        seed = self.seed_for(lead)
        if revision.strip():seed=hashlib.sha256((seed+'|'+revision.strip()).encode('utf-8')).hexdigest()
        number = int(seed[:16], 16)
        archetype = choose(facts['niche'],number)
        palette = PALETTES[(number // len(ARCHETYPES)) % len(PALETTES)]
        output = self.root / (safe_stem(facts["domain"] or facts["company"]) or "lead")
        assets = output / "assets"
        assets.mkdir(parents=True, exist_ok=True)

        recommendations_clean = _values(recommendations, "action", 6)
        gaps_clean = _values(gaps, "title", 5)
        data = {
            "facts": facts,
            "gaps": gaps_clean,
            "recommended_actions": recommendations_clean,
            "contact_label": "Позвонить" if facts["phone"] else ("Написать" if facts["email"] else "Обсудить задачу"),
            "hero_title": facts['company'],
            "archetype": archetype,
            "design_system": archetype,
            "design_seed": seed,
        }
        meta = {
            "generator": "Sitecta Demo Factory",
            "version": self.version,
            "design_seed": seed,
            "archetype": archetype,
            "facts_policy": "Никаких выдуманных коммерческих фактов: используются только данные лида; остальные блоки обозначают предлагаемую структуру.",
        }
        (output / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        (output / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        (assets / "mark.svg").write_text(self._mark_svg(number, palette), encoding="utf-8")
        page,css=render(data,number)
        (output / "styles.css").write_text(css, encoding="utf-8")
        (output / "app.js").write_text(
            "document.querySelectorAll('a[href^=\"#\"]').forEach(a=>a.onclick=e=>{const t=document.querySelector(a.hash);if(t){e.preventDefault();t.scrollIntoView({behavior:'smooth'})}});",
            encoding="utf-8",
        )
        (output / "index.html").write_text(page, encoding="utf-8")
        (output / "README.txt").write_text(
            "Sitecta — фабрика демонстраций 4.1\n\n"
            "Демо создаётся только локально и не публикуется автоматически.\n"
            "Факты, полученные из лида, находятся в data.json. Перед отправкой клиенту проверьте их.\n",
            encoding="utf-8",
        )
        make_zip = settings.demo_export_zip if export_zip is None else export_zip
        zip_path = Path(shutil.make_archive(str(output), "zip", root_dir=output)) if make_zip else None
        return DemoArtifact(seed, archetype, output, output / "index.html", None, zip_path, facts)

    @staticmethod
    def _headline(f: dict[str, Any], archetype: str) -> str:
        place = f" · {f['city']}" if f["city"] else ""
        niche = f["niche"] or "Услуги"
        company = f["company"]
        return {
            "editorial": f"{company}\n{niche}{place}",
            "split": f"{niche}{place}\nбез лишнего пути до контакта",
            "bento": f"{company}.\nВсё важное — на одном экране",
            "catalog": f"{niche}{place}\nструктурировано для выбора",
            "service": f"{company}\nПонятно о направлении и контактах",
            "spotlight": f"Главное о {company}\nс первого экрана",
            "minimal": f"{company}\n{niche}{place}",
            "local": f"{niche}{place}\nрядом и понятно",
        }[archetype]

    @staticmethod
    def _mark_svg(seed: int, p: tuple[str, str, str, str, str]) -> str:
        turn = 8 + seed % 38
        return (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 96 96'>"
            f"<rect width='96' height='96' rx='26' fill='{p[3]}'/>"
            f"<path d='M23 50C23 33 33 22 49 22s25 11 25 27-10 26-25 26S23 66 23 50Z' fill='{p[2]}' opacity='.23'/>"
            f"<rect x='31' y='31' width='34' height='34' rx='10' fill='{p[2]}' transform='rotate({turn} 48 48)'/>"
            f"<circle cx='48' cy='48' r='9' fill='{p[0]}'/>"
            "</svg>"
        )

    @staticmethod
    def _fact_chips(f: dict[str, Any]) -> str:
        esc = html.escape
        chips: list[str] = []
        if f.get("city"):
            chips.append(f"<span>📍 {esc(str(f['city']))}</span>")
        if f.get("rating") is not None:
            rating = f"★ {float(f['rating']):.1f}"
            if f.get("review_count") is not None:
                rating += f" · {int(f['review_count'])} отзывов"
            chips.append(f"<span>{esc(rating)}</span>")
        if f.get("phone"):
            chips.append("<span>Телефон найден</span>")
        if f.get("email"):
            chips.append("<span>E-mail найден</span>")
        return "".join(chips) or "<span>Данные компании собраны Sitecta</span>"

    @classmethod
    def _visual(cls, archetype: str, f: dict[str, Any], number: int) -> str:
        esc = html.escape
        initials = "".join(part[:1] for part in str(f["company"]).split()[:2]).upper() or "S"
        if archetype == "bento":
            return (
                "<div class='visual bento-grid'>"
                f"<div class='tile hero-tile'><b>{esc(initials)}</b><small>{esc(f['niche'])}</small></div>"
                "<div class='tile metric'><span>01</span><b>Оффер</b><small>Сразу на первом экране</small></div>"
                "<div class='tile metric'><span>02</span><b>Доверие</b><small>Факты рядом с CTA</small></div>"
                "<div class='tile metric wide'><span>03</span><b>Контакт</b><small>Без поиска телефона по странице</small></div>"
                "</div>"
            )
        if archetype == "catalog":
            return (
                "<div class='visual catalog-stack'><div class='catalog-head'><span>Структура</span><b>Направления</b></div>"
                + "".join(f"<div class='catalog-row'><span>0{i}</span><b>Раздел {i}</b><em>→</em></div>" for i in range(1, 4))
                + "</div>"
            )
        if archetype == "local":
            address = esc(f.get("address") or f.get("city") or "География уточняется")
            return f"<div class='visual map-card'><div class='map-dot'></div><div class='map-lines'></div><div class='map-caption'><small>География</small><b>{address}</b></div></div>"
        if archetype == "spotlight":
            return f"<div class='visual spotlight-mark'><div class='halo h1'></div><div class='halo h2'></div><b>{esc(initials)}</b><small>{esc(f['niche'])}</small></div>"
        if archetype == "editorial":
            return f"<div class='visual editorial-card'><span>0{(number % 8)+1}</span><blockquote>«Показать главное раньше, чем пользователь начнёт искать его сам»</blockquote><small>концепция структуры</small></div>"
        return f"<div class='visual identity-card'><div class='ring'></div><b>{esc(initials)}</b><span>{esc(f['company'])}</span><small>{esc(f['niche'])}</small></div>"

    @classmethod
    def _html(cls, data: dict[str, Any], number: int) -> str:
        f, esc = data["facts"], html.escape
        archetype = data["archetype"]
        contact = f["phone"] or f["email"] or "Контакты будут уточнены"
        href = f"tel:{f['phone']}" if f["phone"] else (f"mailto:{f['email']}" if f["email"] else "#contact")
        address = f"<p>{esc(f['address'])}</p>" if f["address"] else ""
        title = esc(data["hero_title"]).replace("\n", "<br>")
        fact_chips = cls._fact_chips(f)
        visual = cls._visual(archetype, f, number)

        recs = data.get("recommended_actions") or []
        default_cards = [
            ("01", "Первый экран", "Направление, география и действие — без лишнего поиска."),
            ("02", "Доверие", "Подтверждённые данные компании вынесены ближе к моменту выбора."),
            ("03", "Контакт", "Телефон или e-mail остаются заметными на ключевых экранах."),
        ]
        cards: list[str] = []
        for i, item in enumerate(recs[:3]):
            cards.append(f"<article><span>0{i+1}</span><h3>{esc(item)}</h3><p>Предлагаемый элемент концепции. Финальный текст согласуется перед публикацией.</p></article>")
        for num, head, text in default_cards[len(cards):]:
            cards.append(f"<article><span>{num}</span><h3>{head}</h3><p>{text}</p></article>")

        gaps = data.get("gaps") or []
        evidence_items = "".join(f"<li><i></i><span>{esc(x)}</span></li>" for x in gaps[:4])
        if not evidence_items:
            evidence_items = (
                "<li><i></i><span>Короткий путь от первого экрана к контакту</span></li>"
                "<li><i></i><span>Контактные данные видны без поиска по странице</span></li>"
                "<li><i></i><span>Адаптивная структура для телефона и компьютера</span></li>"
            )

        return f"""<!doctype html>
<html lang='ru'>
<head>
<meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<meta name='color-scheme' content='dark light'><title>{esc(f['company'])} — демонстрация Sitecta</title>
<link rel='stylesheet' href='styles.css'>
</head>
<body class='{archetype}'>
<div class='noise'></div>
<header>
  <a class='brand' href='#top'><img src='assets/mark.svg' alt=''><span><b>{esc(f['company'])}</b><small>{esc(f['niche'])}</small></span></a>
  <nav><a href='#structure'>Структура</a><a href='#evidence'>Логика</a><a href='#contact'>Контакты</a></nav>
  <a class='mini-cta' href='{esc(href)}'>{esc(data['contact_label'])}</a>
</header>
<main id='top'>
<section class='hero'>
  <div class='hero-copy'>
    <p class='eyebrow'>Демонстрационная концепция · {esc(f['city'] or 'география не указана')}</p>
    <h1>{title}</h1>
    <p class='lead'>Современная посадочная подача для направления «{esc(f['niche'])}»: факты компании остаются проверяемыми, а путь до обращения становится короче.</p>
    <div class='actions'><a class='primary' href='{esc(href)}'>{esc(data['contact_label'])}<span>↗</span></a><a class='secondary' href='#structure'>Посмотреть структуру</a></div>
    <div class='facts'>{fact_chips}</div>
  </div>
  {visual}
</section>
<section class='ticker'><span>Понятный оффер</span><i></i><span>Адаптивный макет</span><i></i><span>Контакт без лишних шагов</span><i></i><span>Только проверяемые факты</span></section>
<section id='structure' class='section'>
  <div class='section-head'><p class='eyebrow'>Предлагаемая архитектура</p><h2>Сначала отвечаем на вопрос пользователя.<br>Потом просим действие.</h2><p>Это не финальный сайт и не набор выдуманных обещаний. Это визуальная гипотеза структуры на базе доступных данных компании.</p></div>
  <div class='cards'>{''.join(cards)}</div>
</section>
<section id='evidence' class='section evidence'>
  <div class='evidence-title'><p class='eyebrow'>Основание концепции</p><h2>Что меняется<br>в новой подаче</h2><p>Элементы ниже — наблюдения/структурные задачи из аудита Sitecta либо безопасные UX-элементы концепции.</p></div>
  <div class='evidence-card'><ul>{evidence_items}</ul><div class='evidence-bottom'><span>Desktop + Mobile</span><span>Локальное демо</span></div></div>
</section>
<section class='preview-strip'><div><small>КОМПАНИЯ</small><b>{esc(f['company'])}</b></div><div><small>НАПРАВЛЕНИЕ</small><b>{esc(f['niche'])}</b></div><div><small>ГОРОД</small><b>{esc(f['city'] or '—')}</b></div></section>
<section id='contact' class='contact'>
  <div><p class='eyebrow'>Контактный блок</p><h2>{esc(f['company'])}</h2>{address}<p class='contact-note'>В финальной версии здесь можно разместить подтверждённые реквизиты, график и подходящий способ заявки.</p></div>
  <a class='contact-link' href='{esc(href)}'><small>{'Телефон' if f['phone'] else ('E-mail' if f['email'] else 'Контакт')}</small><b>{esc(contact)}</b><span>↗</span></a>
</section>
</main>
<footer><span>Sitecta · локальная демонстрация, не опубликованный сайт</span><span>{esc(f['domain'])}</span></footer>
<script src='app.js'></script>
</body></html>"""

    @staticmethod
    def _css(archetype: str, p: tuple[str, str, str, str, str], seed: int) -> str:
        bg, fg, accent, panel, accent2 = p
        radius = 14 + seed % 12
        grid = {
            "editorial": "1.18fr .82fr", "split": "1fr 1fr", "bento": ".92fr 1.08fr", "catalog": "1.05fr .95fr",
            "service": "1.16fr .84fr", "spotlight": "1fr", "minimal": "1.28fr .72fr", "local": ".95fr 1.05fr",
        }[archetype]
        align = "center" if archetype == "spotlight" else "left"
        return f"""
:root{{--bg:{bg};--fg:{fg};--accent:{accent};--accent2:{accent2};--panel:{panel};--r:{radius}px}}
*{{box-sizing:border-box}}html{{scroll-behavior:smooth}}body{{margin:0;background:var(--bg);color:var(--fg);font-family:Inter,'Segoe UI',Arial,sans-serif;overflow-x:hidden}}a{{color:inherit;text-decoration:none}}
.noise{{position:fixed;inset:0;pointer-events:none;opacity:.035;z-index:50;background-image:url("data:image/svg+xml,%3Csvg viewBox='0 0 180 180' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.8' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)' opacity='.6'/%3E%3C/svg%3E")}}
header{{height:82px;display:flex;align-items:center;gap:34px;max-width:1320px;margin:auto;padding:0 34px;border-bottom:1px solid color-mix(in srgb,var(--fg) 12%,transparent);position:relative;z-index:5}}.brand{{display:flex;align-items:center;gap:12px;min-width:220px}}.brand img{{width:38px;height:38px}}.brand span{{display:flex;flex-direction:column;gap:2px}}.brand b{{font-size:15px;max-width:250px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}.brand small{{font-size:10px;opacity:.5;text-transform:uppercase;letter-spacing:.08em}}nav{{display:flex;gap:26px;margin-left:auto;font-size:13px;opacity:.72}}nav a:hover{{opacity:1}}.mini-cta{{padding:11px 16px;border:1px solid color-mix(in srgb,var(--fg) 20%,transparent);border-radius:999px;font-size:12px;font-weight:750}}
main{{max-width:1320px;margin:auto;padding:0 34px}}.hero{{min-height:690px;display:grid;grid-template-columns:{grid};align-items:center;gap:70px;padding:74px 0 82px;text-align:{align};position:relative}}.hero-copy{{position:relative;z-index:2}}.eyebrow{{font-size:11px;line-height:1.3;font-weight:850;text-transform:uppercase;letter-spacing:.15em;color:var(--accent);margin:0}}h1{{font-size:clamp(52px,6.4vw,92px);line-height:.94;letter-spacing:-.065em;margin:20px 0 28px;max-width:930px;font-weight:780}}.lead{{max-width:690px;font-size:19px;line-height:1.6;opacity:.68;margin:0}}.actions{{display:flex;gap:10px;margin:34px 0 22px;flex-wrap:wrap}}.primary,.secondary{{min-height:50px;display:inline-flex;align-items:center;justify-content:center;gap:22px;padding:0 21px;border-radius:12px;font-size:13px;font-weight:800}}.primary{{background:var(--accent);color:var(--bg)}}.primary span{{font-size:18px}}.secondary{{border:1px solid color-mix(in srgb,var(--fg) 18%,transparent);background:color-mix(in srgb,var(--panel) 72%,transparent)}}.facts{{display:flex;gap:7px;flex-wrap:wrap}}.facts span{{padding:8px 11px;border-radius:999px;background:color-mix(in srgb,var(--panel) 88%,transparent);border:1px solid color-mix(in srgb,var(--fg) 10%,transparent);font-size:11px;opacity:.84}}
.visual{{position:relative;min-height:500px;border-radius:calc(var(--r) * 1.6);background:linear-gradient(145deg,color-mix(in srgb,var(--panel) 95%,var(--accent) 5%),color-mix(in srgb,var(--panel) 82%,var(--bg)));border:1px solid color-mix(in srgb,var(--fg) 12%,transparent);overflow:hidden;box-shadow:0 30px 80px rgba(0,0,0,.24)}}.identity-card{{display:flex;align-items:center;justify-content:center;flex-direction:column}}.identity-card .ring{{position:absolute;width:72%;aspect-ratio:1;border:1px solid var(--accent);border-radius:50%;opacity:.45;box-shadow:0 0 100px color-mix(in srgb,var(--accent) 22%,transparent)}}.identity-card b{{font-size:100px;letter-spacing:-.08em;position:relative}}.identity-card span{{font-size:15px;font-weight:800;position:relative}}.identity-card small{{opacity:.5;margin-top:7px;position:relative}}
.bento-grid{{display:grid;grid-template-columns:1fr 1fr;grid-template-rows:1.35fr 1fr 1fr;gap:10px;padding:10px;background:transparent;border:0;box-shadow:none}}.tile{{border-radius:var(--r);padding:20px;background:var(--panel);border:1px solid color-mix(in srgb,var(--fg) 10%,transparent);display:flex;flex-direction:column;justify-content:space-between}}.hero-tile{{grid-row:span 2;background:linear-gradient(160deg,var(--accent),var(--accent2));color:var(--bg)}}.hero-tile b{{font-size:76px}}.hero-tile small{{font-weight:800}}.metric span{{color:var(--accent);font-size:11px;font-weight:900}}.metric b{{font-size:25px}}.metric small{{opacity:.55}}.metric.wide{{grid-column:1/-1}}
.catalog-stack{{padding:18px;display:flex;flex-direction:column;justify-content:center;gap:8px}}.catalog-head{{display:flex;align-items:end;justify-content:space-between;padding:18px 12px 24px}}.catalog-head span{{opacity:.45;font-size:12px;text-transform:uppercase;letter-spacing:.12em}}.catalog-head b{{font-size:30px}}.catalog-row{{display:grid;grid-template-columns:50px 1fr 30px;align-items:center;min-height:88px;padding:0 18px;border-radius:14px;background:color-mix(in srgb,var(--fg) 5%,var(--panel));border:1px solid color-mix(in srgb,var(--fg) 9%,transparent)}}.catalog-row span{{color:var(--accent);font-size:11px;font-weight:900}}.catalog-row b{{font-size:20px}}.catalog-row em{{font-size:25px;font-style:normal;color:var(--accent)}}
.map-card{{background:linear-gradient(135deg,var(--panel),color-mix(in srgb,var(--accent) 13%,var(--panel)))}}.map-lines{{position:absolute;inset:-15%;opacity:.22;background:repeating-linear-gradient(18deg,transparent 0 34px,var(--fg) 35px 36px),repeating-linear-gradient(110deg,transparent 0 58px,var(--accent) 59px 60px);transform:rotate(-5deg)}}.map-dot{{position:absolute;width:28px;height:28px;background:var(--accent);border:8px solid color-mix(in srgb,var(--accent) 20%,var(--bg));border-radius:50%;left:58%;top:38%;box-shadow:0 0 0 20px color-mix(in srgb,var(--accent) 8%,transparent)}}.map-caption{{position:absolute;left:26px;right:26px;bottom:26px;background:color-mix(in srgb,var(--bg) 82%,transparent);backdrop-filter:blur(12px);border-radius:14px;padding:20px;border:1px solid color-mix(in srgb,var(--fg) 12%,transparent);display:flex;flex-direction:column;gap:7px}}.map-caption small{{opacity:.5;text-transform:uppercase;letter-spacing:.1em}}.map-caption b{{font-size:18px}}
.spotlight-mark{{max-width:620px;margin:auto;display:flex;align-items:center;justify-content:center;flex-direction:column;background:transparent;border:0;box-shadow:none}}.spotlight-mark .halo{{position:absolute;border-radius:50%;border:1px solid var(--accent)}}.spotlight-mark .h1{{width:360px;height:360px;opacity:.35}}.spotlight-mark .h2{{width:480px;height:480px;opacity:.12}}.spotlight-mark b{{font-size:112px;position:relative}}.spotlight-mark small{{position:relative;opacity:.55}}
.editorial-card{{padding:40px;display:flex;flex-direction:column;justify-content:space-between}}.editorial-card>span{{font-size:12px;color:var(--accent);font-weight:900}}blockquote{{font-family:Georgia,serif;font-size:38px;line-height:1.12;letter-spacing:-.035em;margin:0}}.editorial-card small{{opacity:.45;text-transform:uppercase;letter-spacing:.12em}}
.ticker{{min-height:66px;display:flex;align-items:center;justify-content:space-between;gap:18px;border-top:1px solid color-mix(in srgb,var(--fg) 12%,transparent);border-bottom:1px solid color-mix(in srgb,var(--fg) 12%,transparent);font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.1em;white-space:nowrap;overflow:hidden}}.ticker i{{width:5px;height:5px;background:var(--accent);border-radius:50%;flex:0 0 auto}}
.section{{padding:118px 0;border-bottom:1px solid color-mix(in srgb,var(--fg) 12%,transparent)}}.section-head{{display:grid;grid-template-columns:.65fr 1.6fr .75fr;gap:38px;align-items:start;margin-bottom:48px}}h2{{font-size:clamp(38px,4.6vw,64px);line-height:1.02;letter-spacing:-.05em;margin:0;font-weight:760}}.section-head>p:last-child,.evidence-title>p:last-child{{font-size:15px;line-height:1.7;opacity:.55;margin:4px 0 0}}.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}}.cards article{{min-height:250px;padding:26px;border-radius:var(--r);background:var(--panel);border:1px solid color-mix(in srgb,var(--fg) 10%,transparent);display:flex;flex-direction:column}}.cards article>span{{color:var(--accent);font-size:11px;font-weight:900}}.cards h3{{font-size:24px;line-height:1.15;margin:auto 0 14px;letter-spacing:-.025em}}.cards p{{font-size:13px;line-height:1.6;opacity:.55;margin:0}}
.evidence{{display:grid;grid-template-columns:1fr 1fr;gap:80px;align-items:start}}.evidence-title h2{{margin:18px 0 28px}}.evidence-card{{padding:10px;border-radius:calc(var(--r) * 1.3);background:var(--panel);border:1px solid color-mix(in srgb,var(--fg) 10%,transparent)}}.evidence-card ul{{list-style:none;padding:0;margin:0}}.evidence-card li{{min-height:86px;padding:18px;display:grid;grid-template-columns:14px 1fr;gap:14px;align-items:center;border-bottom:1px solid color-mix(in srgb,var(--fg) 9%,transparent);font-size:15px;line-height:1.45}}.evidence-card li:last-child{{border-bottom:0}}.evidence-card i{{width:8px;height:8px;background:var(--accent);border-radius:50%}}.evidence-bottom{{display:flex;justify-content:space-between;padding:18px;color:var(--accent);font-size:10px;font-weight:900;text-transform:uppercase;letter-spacing:.1em}}
.preview-strip{{display:grid;grid-template-columns:repeat(3,1fr);padding:34px 0;border-bottom:1px solid color-mix(in srgb,var(--fg) 12%,transparent)}}.preview-strip>div{{padding:0 26px;border-right:1px solid color-mix(in srgb,var(--fg) 12%,transparent);display:flex;flex-direction:column;gap:8px}}.preview-strip>div:first-child{{padding-left:0}}.preview-strip>div:last-child{{border-right:0}}.preview-strip small{{font-size:9px;letter-spacing:.12em;opacity:.4}}.preview-strip b{{font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.contact{{margin:94px 0 62px;padding:46px;border-radius:calc(var(--r) * 1.5);background:var(--accent);color:var(--bg);display:grid;grid-template-columns:1fr .8fr;gap:60px;align-items:end}}.contact .eyebrow{{color:var(--bg);opacity:.65}}.contact h2{{margin:15px 0 18px}}.contact p{{max-width:580px;line-height:1.55}}.contact-note{{font-size:12px;opacity:.65}}.contact-link{{min-height:120px;padding:20px 0;border-top:1px solid color-mix(in srgb,var(--bg) 34%,transparent);border-bottom:1px solid color-mix(in srgb,var(--bg) 34%,transparent);display:grid;grid-template-columns:1fr auto;align-items:center;gap:6px}}.contact-link small{{grid-column:1/-1;text-transform:uppercase;letter-spacing:.1em;opacity:.55}}.contact-link b{{font-size:clamp(18px,2.4vw,32px);overflow-wrap:anywhere}}.contact-link span{{font-size:28px}}
footer{{max-width:1320px;margin:auto;padding:26px 34px 38px;display:flex;justify-content:space-between;gap:20px;font-size:10px;letter-spacing:.05em;text-transform:uppercase;opacity:.42}}
body.editorial h1{{font-family:Georgia,serif;font-weight:500;letter-spacing:-.055em}}body.editorial .primary{{border-radius:999px}}body.editorial .visual{{transform:rotate(1.5deg)}}
body.split .hero:before{{content:'';position:absolute;top:0;bottom:0;left:50%;width:1px;background:color-mix(in srgb,var(--fg) 10%,transparent)}}body.split .visual{{border-radius:4px}}
body.catalog .hero{{align-items:stretch}}body.catalog .hero-copy{{align-self:center}}body.catalog .cards{{grid-template-columns:1fr 1fr 1fr}}
body.service .hero{{background:radial-gradient(circle at 74% 35%,color-mix(in srgb,var(--accent) 13%,transparent),transparent 32%)}}
body.spotlight .hero{{grid-template-columns:1fr;justify-items:center;min-height:760px}}body.spotlight .hero-copy{{display:flex;flex-direction:column;align-items:center;max-width:960px}}body.spotlight .lead{{text-align:center}}body.spotlight .visual{{min-height:260px;width:100%}}
body.minimal .visual{{min-height:430px;background:transparent;box-shadow:none;border-radius:0;border-width:0 0 1px 1px}}body.minimal .primary{{background:transparent;color:var(--fg);border:1px solid var(--fg)}}body.minimal .ticker{{opacity:.65}}
body.local .primary{{border-radius:999px}}body.local .hero{{gap:42px}}
@media(max-width:900px){{header{{height:70px;padding:0 18px}}nav{{display:none}}.brand{{min-width:0;max-width:55%}}.mini-cta{{margin-left:auto}}main{{padding:0 18px}}.hero{{min-height:auto;grid-template-columns:1fr!important;gap:34px;padding:54px 0}}body.split .hero:before{{display:none}}h1{{font-size:clamp(44px,12vw,68px)}}.visual{{min-height:360px;max-height:460px}}.spotlight-mark{{min-height:280px}}.section{{padding:78px 0}}.section-head,.evidence{{grid-template-columns:1fr;gap:26px}}.cards{{grid-template-columns:1fr!important}}.cards article{{min-height:190px}}.preview-strip{{grid-template-columns:1fr}}.preview-strip>div{{padding:18px 0;border-right:0;border-bottom:1px solid color-mix(in srgb,var(--fg) 10%,transparent)}}.contact{{grid-template-columns:1fr;padding:28px;gap:28px}}.ticker{{justify-content:flex-start;gap:16px}}footer{{padding:24px 18px;flex-direction:column}}}}
@media(max-width:520px){{.mini-cta{{display:none}}.hero{{padding-top:42px}}.lead{{font-size:16px}}.actions{{display:grid}}.primary,.secondary{{width:100%}}.facts{{display:grid;grid-template-columns:1fr 1fr}}.facts span{{text-align:center}}.visual{{min-height:330px}}.bento-grid{{grid-template-rows:1fr 1fr 1fr}}.hero-tile{{grid-row:auto;grid-column:1/-1}}blockquote{{font-size:28px}}.ticker span:nth-of-type(n+3),.ticker i:nth-of-type(n+3){{display:none}}}}
"""

    async def render_preview(self, artifact: DemoArtifact) -> DemoArtifact:
        from playwright.async_api import async_playwright

        preview = artifact.output_dir / "preview.png"
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                await page.goto(artifact.index_path.resolve().as_uri(), wait_until="load", timeout=15_000)
                try:
                    await page.evaluate("document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve()")
                except Exception:
                    pass
                await page.wait_for_timeout(350)
                await page.screenshot(path=str(preview), full_page=False, animations="disabled")
                await page.set_viewport_size({'width':390,'height':844})
                await page.screenshot(path=str(artifact.output_dir/'preview_mobile.png'),full_page=False,animations='disabled')
            finally:
                await browser.close()
        if artifact.zip_path:
            shutil.make_archive(str(artifact.zip_path.with_suffix('')), 'zip', root_dir=artifact.output_dir)
        return DemoArtifact(
            artifact.design_seed,
            artifact.archetype,
            artifact.output_dir,
            artifact.index_path,
            preview,
            artifact.zip_path,
            artifact.facts,
        )
