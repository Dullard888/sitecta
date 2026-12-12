from __future__ import annotations

import hashlib
import re
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup

EMAIL_RE = re.compile(r"(?<![\w.-])([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})", re.I)
PHONE_RE = re.compile(r"(?:(?:\+7|8)[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2})")
TG_RE = re.compile(r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})", re.I)
VK_RE = re.compile(r"(?:https?://)?(?:www\.)?vk\.com/([A-Za-z0-9_.-]+)", re.I)
MAX_RE = re.compile(r"(?:https?://)?(?:www\.)?max\.ru/(?:u/)?([A-Za-z0-9_.-]+)", re.I)

CONTACT_HINTS = (
    "contact", "contacts", "kontakty", "контакт", "о-компании", "о_компании", "about",
    "company", "requisites", "реквизит", "feedback", "связаться", "address", "адрес",
)

EXCLUDED_EMAIL_LOCALPARTS = {"example", "test", "noreply", "no-reply", "webmaster"}

NICHES: dict[str, tuple[str, ...]] = {
    "строительство": ("строитель", "ремонт квартир", "ремонт домов", "фасад", "кровл", "фундамент", "стройматериал"),
    "производство": ("производств", "завод", "фабрик", "цех", "изготовлен"),
    "мебель": ("мебел", "кухн", "шкаф", "диван", "столяр"),
    "авто": ("автосервис", "сто ", "автомоб", "ремонт автомобил", "шиномонтаж", "кузов", "автозапчаст"),
    "медицина": ("клиник", "стоматолог", "медицин", "диагност", "врач", "лечение"),
    "юристы": ("юридичес", "адвокат", "юрист", "правовая", "банкротств"),
    "недвижимость": ("недвижим", "риелтор", "риэлтор", "квартир", "застройщик"),
    "логистика": ("логист", "грузоперев", "перевозк", "доставк", "транспортн"),
    "образование": ("обучен", "курсы", "школа", "учебн", "образован"),
    "туризм/отели": ("отель", "гостиниц", "туризм", "туроператор", "санатор", "база отдыха"),
    "оборудование": ("оборудован", "станк", "техник", "компрессор", "инструмент"),
    "окна/двери": ("окна", "двери", "остеклен", "пвх"),
    "красота": ("салон красоты", "косметолог", "парикмах", "барбершоп", "маникюр"),
    "бухгалтерия": ("бухгалтер", "аудит", "налог", "1с"),
    "опт/торговля": ("оптов", "поставщик", "каталог", "магазин", "продажа"),
}

CITY_NAMES = (
    "Москва", "Санкт-Петербург", "Краснодар", "Сочи", "Ростов-на-Дону", "Екатеринбург", "Казань",
    "Новосибирск", "Красноярск", "Самара", "Уфа", "Челябинск", "Пермь", "Омск", "Воронеж",
    "Волгоград", "Нижний Новгород", "Тюмень", "Иркутск", "Хабаровск", "Владивосток", "Барнаул",
    "Саратов", "Оренбург", "Кемерово", "Томск", "Рязань", "Тула", "Калуга", "Ярославль",
    "Ставрополь", "Анапа", "Новороссийск", "Геленджик", "Улан-Удэ", "Чита", "Якутск",
)


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html or "", "lxml")


def visible_text(html: str) -> str:
    s = soup(html)
    for tag in s(["script", "style", "noscript", "svg"]):
        tag.decompose()
    return " ".join(s.stripped_strings)


def extract_title(html: str) -> str:
    s = soup(html)
    if s.title and s.title.string:
        return " ".join(s.title.string.split())[:250]
    return ""


def extract_h1(html: str) -> str:
    s = soup(html)
    h1 = s.find("h1")
    return " ".join(h1.stripped_strings)[:300] if h1 else ""


def extract_description(html: str) -> str:
    s = soup(html)
    tag = s.find("meta", attrs={"name": re.compile("^description$", re.I)})
    if tag and tag.get("content"):
        return " ".join(str(tag.get("content")).split())[:500]
    return ""


def extract_company(html: str) -> str:
    text = visible_text(html)
    patterns = [
        r"\b(?:ООО|АО|ПАО|ЗАО)\s+[«\"']?([^\n|<>]{2,80})",
        r"\bИП\s+([А-ЯЁA-Z][^\n|<>]{2,80})",
    ]
    for p in patterns:
        m = re.search(p, text, re.I)
        if m:
            return re.sub(r"\s+", " ", m.group(0)).strip(" .,;|»\"'")[:140]
    return ""


def extract_city(html: str) -> str:
    text = visible_text(html)
    for city in CITY_NAMES:
        if re.search(rf"\b{re.escape(city)}\b", text, re.I):
            return city
    m = re.search(r"\b(?:г\.?\s*)?([А-ЯЁ][а-яё-]{2,30}),?\s+(?:ул\.|улица|проспект|пр-т|шоссе|пер\.)\b", text)
    return m.group(1) if m else ""


def detect_niche(html: str) -> str:
    text = visible_text(html).lower()[:300_000]
    best = (0, "другое")
    for niche, words in NICHES.items():
        score = sum(text.count(w) for w in words)
        if score > best[0]:
            best = (score, niche)
    return best[1] if best[0] else "другое"


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) == 11 and digits.startswith("7"):
        return "+" + digits
    return ""


def _valid_email(email: str) -> bool:
    email = email.lower().strip(" .,:;()[]<>'\"")
    if "@" not in email:
        return False
    local, host = email.split("@", 1)
    if local in EXCLUDED_EMAIL_LOCALPARTS or host.endswith(("example.com", "example.ru")):
        return False
    if any(email.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".css", ".js")):
        return False
    return True


def extract_contacts(html: str) -> dict[str, list[str]]:
    s = soup(html)
    raw = (html or "") + "\n" + visible_text(html)

    emails = {m.group(1).lower() for m in EMAIL_RE.finditer(raw) if _valid_email(m.group(1))}
    phones = {normalize_phone(m.group(0)) for m in PHONE_RE.finditer(raw)}
    phones.discard("")

    # Explicit hrefs are particularly reliable.
    for a in s.find_all("a", href=True):
        href = str(a.get("href", "")).strip()
        if href.lower().startswith("mailto:"):
            value = href.split(":", 1)[1].split("?", 1)[0].strip().lower()
            if _valid_email(value):
                emails.add(value)
        elif href.lower().startswith("tel:"):
            p = normalize_phone(href.split(":", 1)[1])
            if p:
                phones.add(p)

    telegram = {"https://t.me/" + m.group(1) for m in TG_RE.finditer(raw)}
    vk = {"https://vk.com/" + m.group(1) for m in VK_RE.finditer(raw)}
    max_links = {"https://max.ru/" + m.group(1) for m in MAX_RE.finditer(raw)}
    return {
        "emails": sorted(emails)[:20],
        "phones": sorted(phones)[:20],
        "telegram": sorted(telegram)[:20],
        "vk": sorted(vk)[:20],
        "max": sorted(max_links)[:20],
    }


def merge_contacts(*items: dict[str, list[str]]) -> dict[str, list[str]]:
    keys = ("emails", "phones", "telegram", "vk", "max")
    return {k: sorted({v for item in items for v in item.get(k, [])})[:30] for k in keys}


def find_contact_pages(base_url: str, html: str, limit: int = 5) -> list[str]:
    s = soup(html)
    host = urlparse(base_url).netloc.lower()
    found: list[str] = []
    for a in s.find_all("a", href=True):
        href = str(a.get("href", "")).strip()
        label = " ".join(a.stripped_strings).lower()
        target = urljoin(base_url, href)
        p = urlparse(target)
        hay = (href + " " + label).lower()
        if p.scheme in {"http", "https"} and p.netloc.lower() == host and any(h in hay for h in CONTACT_HINTS):
            clean = target.split("#", 1)[0]
            if clean not in found:
                found.append(clean)
                if len(found) >= limit:
                    break
    return found


def extract_brand_assets(base_url: str, html: str) -> dict[str, str]:
    s = soup(html)
    logo = ""
    og_image = ""
    for img in s.find_all("img", src=True):
        hay = " ".join([
            str(img.get("class", "")), str(img.get("id", "")), str(img.get("alt", "")), str(img.get("src", ""))
        ]).lower()
        if "logo" in hay or "логотип" in hay:
            logo = urljoin(base_url, str(img["src"]))
            break
    og = s.find("meta", attrs={"property": "og:image"})
    if og and og.get("content"):
        og_image = urljoin(base_url, str(og.get("content")))
    return {"logo_url": logo, "og_image_url": og_image}


def activity_signal(html: str) -> bool:
    text = visible_text(html)
    return bool(re.search(r"\b202[5-6]\b", text))


def is_parking_or_stub(html: str, title: str = "") -> bool:
    text = (title + " " + visible_text(html)[:50_000]).lower()
    phrases = (
        "домен продается", "домен продаётся", "купить этот домен", "domain is for sale", "parking page",
        "срок регистрации домена", "этот домен припаркован", "website coming soon", "сайт в разработке",
    )
    return any(p in text for p in phrases) or len(visible_text(html)) < 80


def contact_fingerprint(contacts: dict[str, list[str]]) -> str:
    parts = sorted((contacts.get("phones") or []) + (contacts.get("emails") or []))
    if not parts:
        return ""
    return hashlib.sha1("|".join(parts).encode("utf-8", errors="ignore")).hexdigest()


def extract_city_with_confidence(html: str) -> tuple[str, int, str]:
    """Best-effort city with a transparent confidence score.

    Structured/local-address signals outrank generic mentions in page copy. The
    confidence is intended for filtering/ranking, not as a legal/geocoding claim.
    """
    s = soup(html)
    # Schema.org / microdata is the strongest local signal available without an
    # external geocoding provider.
    for tag in s.find_all(attrs={"itemprop": re.compile("addressLocality", re.I)}):
        value = " ".join(tag.stripped_strings).strip()
        if 2 <= len(value) <= 80:
            return value, 96, "schema.org addressLocality"
    for script in s.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        raw = script.string or script.get_text(" ", strip=True)
        m = re.search(r'"addressLocality"\s*:\s*"([^"\\]{2,80})"', raw or "", re.I)
        if m:
            return m.group(1).strip(), 95, "JSON-LD addressLocality"

    text = visible_text(html)
    # Explicit address-like occurrence is much safer than a city in marketing copy.
    m = re.search(r"\b(?:г\.?|город)\s*([А-ЯЁ][А-Яа-яёЁ.-]{2,40})\s*,?\s*(?:ул\.?|улица|проспект|пр-т|шоссе|пер\.?|наб\.?|пл\.?)", text, re.I)
    if m:
        return m.group(1).strip(), 88, "address pattern"
    for city in CITY_NAMES:
        if re.search(rf"(?:адрес|контакты|офис|находимся|г\.?|город)\W{{0,30}}{re.escape(city)}\b", text, re.I):
            return city, 80, "contact/address context"
    for city in CITY_NAMES:
        if re.search(rf"\b{re.escape(city)}\b", text, re.I):
            return city, 58, "page mention"
    return "", 0, ""


def detect_niche_with_confidence(html: str) -> tuple[str, int, list[str]]:
    """Weighted niche classification with confidence/evidence for CRM filtering."""
    s = soup(html)
    title = (s.title.get_text(" ", strip=True) if s.title else "").lower()
    h1 = " ".join(x.get_text(" ", strip=True) for x in s.find_all("h1")[:3]).lower()
    desc_tag = s.find("meta", attrs={"name": re.compile("^description$", re.I)})
    desc = str(desc_tag.get("content") or "").lower() if desc_tag else ""
    body = visible_text(html).lower()[:300_000]
    scored: list[tuple[float, str, list[str]]] = []
    for niche, words in NICHES.items():
        score = 0.0; evidence: list[str] = []
        for w in words:
            hits = body.count(w)
            local = (6 if w in title else 0) + (5 if w in h1 else 0) + (3 if w in desc else 0) + min(8, hits)
            if local:
                score += local
                evidence.append(w)
        scored.append((score, niche, evidence[:8]))
    scored.sort(reverse=True)
    best_score, best_niche, evidence = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0
    if best_score <= 0:
        return "другое", 0, []
    # Confidence rises with both absolute evidence and separation from runner-up.
    separation = max(0.0, best_score - second)
    confidence = int(max(35, min(98, 45 + best_score * 2.0 + separation * 2.5)))
    return best_niche, confidence, evidence
