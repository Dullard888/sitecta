from __future__ import annotations

import re
from bs4 import BeautifulSoup
from .extract import visible_text, activity_signal

OLD_LIB_PATTERNS = [
    (re.compile(r"jquery(?:-|\.)1\.[0-9]", re.I), "старый jQuery 1.x", 5),
    (re.compile(r"bootstrap(?:\.min)?\.(?:css|js)[^\n\"']*3\.", re.I), "Bootstrap 3", 4),
    (re.compile(r"(?:joomla!?)\s*1\.[0-9]", re.I), "очень старая Joomla", 8),
]

BUSINESS_WORDS = (
    "цена", "стоимость", "заказать", "купить", "услуг", "каталог", "доставка", "оплата",
    "расчет", "расчёт", "заявк", "клиент", "производ", "компания", "ооо", " ип ", "инн",
    "огрн", "офис", "магазин", "салон", "клиника", "прайс", "коммерческое предложение",
)
CTA_WORDS = (
    "заказать", "оставить заявку", "получить консультацию", "позвонить", "купить", "рассчитать",
    "расчитать", "записаться", "обратный звонок", "связаться", "получить расчёт", "получить расчет",
)
NONCOMMERCIAL = (
    "официальный сайт администрации", "муниципальное образование", "бюджетное учреждение",
    "государственное бюджетное", "общеобразовательная школа", "детский сад", "библиотека",
)


def _add(features: dict, name: str, value) -> None:
    features[name] = value


def design_score(html: str, final_url: str, render: dict | None = None, pagespeed: dict | None = None) -> tuple[int, list[str], dict]:
    s = BeautifulSoup(html or "", "lxml")
    text = " ".join(s.stripped_strings)
    low = (html or "").lower()
    score = 0
    reasons: list[str] = []
    f: dict[str, float | int | bool] = {}

    viewport = bool(s.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)}))
    _add(f, "has_viewport", viewport)
    if not viewport:
        score += 15
        reasons.append("нет mobile viewport")

    old_tags = sum(len(s.find_all(tag)) for tag in ("font", "center", "marquee", "frameset", "frame"))
    _add(f, "old_tags", old_tags)
    if old_tags:
        pts = min(16, 5 + old_tags * 2)
        score += pts
        reasons.append(f"устаревшие HTML-теги ({old_tags})")

    flash = len(s.find_all(["object", "embed", "applet"]))
    _add(f, "legacy_embed", flash)
    if flash:
        score += min(12, 6 + flash * 2)
        reasons.append("старые object/embed/applet элементы")

    tables = len(s.find_all("table"))
    _add(f, "tables", tables)
    if tables >= 5:
        score += min(10, 5 + tables // 4)
        reasons.append(f"много таблиц в разметке ({tables})")

    styled = len(s.find_all(style=True))
    all_tags = max(1, len(s.find_all(True)))
    inline_ratio = styled / all_tags
    _add(f, "inline_style_ratio", round(inline_ratio, 4))
    if inline_ratio > 0.20:
        score += 6
        reasons.append("много inline-стилей")

    deprecated_attrs = len(s.find_all(attrs={"bgcolor": True})) + len(s.find_all(attrs={"align": True}))
    _add(f, "deprecated_attrs", deprecated_attrs)
    if deprecated_attrs >= 4:
        score += 5
        reasons.append("устаревшие HTML-атрибуты оформления")

    no_https = final_url.lower().startswith("http://")
    _add(f, "http_only", no_https)
    if no_https:
        score += 8
        reasons.append("сайт работает без HTTPS")

    old_libs = 0
    for pattern, reason, points in OLD_LIB_PATTERNS:
        if pattern.search(low):
            score += points
            old_libs += 1
            reasons.append(reason)
    _add(f, "old_libraries", old_libs)

    years = [int(y) for y in re.findall(r"(?:©|copyright)?\s*(20\d{2})", text, re.I)]
    latest_year = max(years) if years else 0
    _add(f, "copyright_year", latest_year)
    if latest_year and latest_year <= 2021:
        score += 5
        reasons.append(f"давно не обновлён copyright ({latest_year})")

    fixed_wide = bool(re.search(r"(?:width|min-width)\s*:\s*(?:9\d\d|1\d{3})px", low))
    _add(f, "fixed_wide_layout", fixed_wide)
    if fixed_wide:
        score += 9
        reasons.append("фиксированная широкая desktop-вёрстка")

    has_media = "@media" in low
    _add(f, "has_media_queries", has_media)
    if not has_media and not viewport:
        score += 4
        reasons.append("не видно признаков адаптивных media queries")

    spacer = bool(re.search(r"(?:spacer\.gif|1x1\.(?:gif|png)|transparent\.gif)", low, re.I))
    _add(f, "spacer_images", spacer)
    if spacer:
        score += 4
        reasons.append("старые spacer/1x1 изображения в верстке")

    if render:
        overflow = bool(render.get("horizontal_overflow"))
        tiny = float(render.get("tiny_text_ratio", 0) or 0)
        viewport_fit = float(render.get("viewport_fit_ratio", 1) or 1)
        _add(f, "horizontal_overflow", overflow)
        _add(f, "tiny_text_ratio", round(tiny, 4))
        _add(f, "viewport_fit_ratio", round(viewport_fit, 4))
        if overflow:
            score += 18
            reasons.append("горизонтальный скролл на мобильном")
        if tiny > 0.22:
            score += 8
            reasons.append("много слишком мелкого текста на мобильном")
        if viewport_fit > 1.15:
            score += 6
            reasons.append("контент заметно шире мобильного экрана")

    if pagespeed:
        perf = pagespeed.get("performance")
        bp = pagespeed.get("best_practices")
        seo = pagespeed.get("seo")
        _add(f, "pagespeed_performance", perf if perf is not None else -1)
        _add(f, "pagespeed_best_practices", bp if bp is not None else -1)
        _add(f, "pagespeed_seo", seo if seo is not None else -1)
        if isinstance(perf, int) and perf < 40:
            score += 7
            reasons.append(f"низкий Lighthouse Performance ({perf})")
        elif isinstance(perf, int) and perf < 60:
            score += 4
            reasons.append(f"слабый Lighthouse Performance ({perf})")
        if isinstance(bp, int) and bp < 60:
            score += 3
            reasons.append(f"слабый Lighthouse Best Practices ({bp})")

    return min(score, 100), reasons, f


def business_score(html: str, contacts: dict[str, list[str]], contact_pages: list[str] | None = None) -> tuple[int, list[str], dict]:
    text = visible_text(html).lower()
    score = 0
    reasons: list[str] = []
    f: dict[str, float | int | bool] = {}

    phones = len(contacts.get("phones") or [])
    emails = len(contacts.get("emails") or [])
    messengers = sum(len(contacts.get(k) or []) for k in ("telegram", "vk", "max"))
    _add(f, "phone_count", phones)
    _add(f, "email_count", emails)
    _add(f, "messenger_count", messengers)

    if phones:
        score += 30
        reasons.append("есть прямой телефон для обзвона")
    if emails:
        score += 8
        reasons.append("есть email")
    if messengers:
        score += 5
        reasons.append("есть соцсеть/мессенджер")

    matches = sum(1 for word in BUSINESS_WORDS if word in text)
    _add(f, "business_word_hits", matches)
    if matches >= 2:
        score += min(14, 6 + matches)
        reasons.append("явные коммерческие товары/услуги")

    legal = bool(re.search(r"\b(?:ооо|ао|пао|зао|ип|инн|огрн)\b", text))
    _add(f, "has_legal_entity", legal)
    if legal:
        score += 14
        reasons.append("есть признаки юрлица/ИП")

    cta = any(w in text for w in CTA_WORDS)
    _add(f, "has_cta", cta)
    if cta:
        score += 10
        reasons.append("есть коммерческий CTA")

    prices = "₽" in text or "руб" in text or bool(re.search(r"\b\d[\d\s]{2,}\s*(?:р\.|₽|руб)", text))
    _add(f, "has_prices", prices)
    if prices:
        score += 8
        reasons.append("есть цены/стоимость")

    has_address = bool(re.search(r"\b(?:ул\.|улица|проспект|пр-т|шоссе|офис|д\.\s*\d|дом\s+\d)", text))
    _add(f, "has_address", has_address)
    if has_address:
        score += 7
        reasons.append("есть физический адрес/офис")

    cp = len(contact_pages or [])
    _add(f, "contact_page_count", cp)
    if cp:
        score += 4
        reasons.append("есть отдельная страница контактов")

    active = activity_signal(html)
    _add(f, "recent_activity", active)
    if active:
        score += 5
        reasons.append("на сайте встречается актуальная дата 2025–2026")

    noncommercial = any(x in text for x in NONCOMMERCIAL)
    _add(f, "noncommercial_hint", noncommercial)
    if noncommercial:
        score -= 22
        reasons.append("похоже на некоммерческую/бюджетную организацию")

    return max(0, min(score, 100)), reasons, f


def lead_score(design: int, business: int, has_phone: bool) -> int:
    # Phone availability is critical because the user's workflow is outbound calling.
    total = design * 0.55 + business * 0.45
    if has_phone:
        total += 4
    elif business < 55:
        total -= 8
    return max(0, min(100, round(total)))


def make_pitch(reasons: list[str], niche: str, city: str, phone: bool) -> list[str]:
    out: list[str] = []
    for r in reasons:
        if any(key in r.lower() for key in ("мобиль", "скролл", "viewport", "мелкого текста")):
            out.append("На телефоне сайт выглядит/работает слабее, чем мог бы — это хороший заход в разговоре.")
            break
    for r in reasons:
        if any(key in r.lower() for key in ("устар", "таблиц", "inline", "desktop", "copyright")):
            out.append("Есть конкретные признаки устаревшей верстки/визуала — можно предложить редизайн без абстрактной критики.")
            break
    if niche and niche != "другое":
        out.append(f"Ниша: {niche}. Можно говорить про заявки и доверие именно в этой сфере.")
    if city:
        out.append(f"Город: {city}. Удобно персонализировать звонок локальным контекстом.")
    if phone:
        out.append("Есть прямой телефон — лид пригоден именно для обзвона.")
    return out[:5]


def contact_score(contacts: dict[str, list[str]], features: dict | None = None) -> tuple[int, list[str]]:
    """How easy it is to reach the business by a human salesperson."""
    features = features or {}
    score = 0
    reasons: list[str] = []
    phones = len(contacts.get("phones") or [])
    emails = len(contacts.get("emails") or [])
    messengers = sum(len(contacts.get(k) or []) for k in ("telegram", "vk", "max"))
    if phones:
        score += 62
        reasons.append("есть прямой телефон")
        if phones >= 2:
            score += 8
            reasons.append("несколько телефонных контактов")
    if emails:
        score += 15
        reasons.append("есть email")
    if messengers:
        score += 10
        reasons.append("есть мессенджер/соцсеть")
    if features.get("has_address"):
        score += 5
    return max(0, min(100, score)), reasons


def alive_score(html: str, http_status: int | None, features: dict | None = None) -> tuple[int, list[str]]:
    """Heuristic confidence that the business/site is still alive enough to call."""
    features = features or {}
    text = visible_text(html).lower()
    score = 35
    reasons: list[str] = []
    if http_status and 200 <= http_status < 400:
        score += 20
        reasons.append("сайт отвечает")
    if features.get("recent_activity"):
        score += 25
        reasons.append("есть свежая активность/даты")
    if features.get("has_cta"):
        score += 8
    if features.get("has_prices"):
        score += 7
    if re.search(r"\b2026\b|\b2025\b", text):
        score += 10
    if any(x in text for x in ("деятельность прекращена", "компания закрыта", "сайт закрыт", "домен продается", "домен продаётся")):
        score -= 70
        reasons.append("есть признак закрытия/продажи домена")
    return max(0, min(100, score)), reasons


def money_score(business: int, html: str, features: dict | None = None) -> tuple[int, list[str]]:
    """Proxy for ability/willingness to pay for web work; intentionally conservative."""
    features = features or {}
    text = visible_text(html).lower()
    score = round(business * 0.72)
    reasons: list[str] = []
    if features.get("has_prices"):
        score += 7
        reasons.append("есть коммерческие цены")
    if features.get("has_legal_entity"):
        score += 8
        reasons.append("есть юрлицо/ИП")
    if features.get("has_address"):
        score += 4
    if any(w in text for w in ("филиал", "филиалы", "сеть", "дилер", "оптом", "производство", "завод", "клиника")):
        score += 8
        reasons.append("есть признаки более крупного бизнеса")
    return max(0, min(100, score)), reasons


def composite_lead_score(need: int, money: int, contact: int, alive: int) -> int:
    """Commercial priority: need x ability to pay x reachability x alive confidence."""
    total = need * 0.38 + money * 0.27 + contact * 0.25 + alive * 0.10
    if contact < 20:
        total -= 12
    if alive < 35:
        total -= 15
    return max(0, min(100, round(total)))
