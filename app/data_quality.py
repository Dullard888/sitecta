from __future__ import annotations

import re
from urllib.parse import urlparse


def normalize_phone(value: str) -> str | None:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) == 10:
        digits = "7" + digits
    if len(digits) < 10 or len(digits) > 15:
        return None
    return "+" + digits


def normalize_email(value: str) -> str | None:
    v = (value or "").strip().strip(".,;:()[]<>").lower()
    if not re.fullmatch(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}", v, re.I):
        return None
    if any(x in v for x in ("example.com", "domain.com", "email.ru")):
        return None
    return v


def normalize_domain(value: str) -> str:
    raw = (value or "").strip().lower()
    if "://" in raw:
        raw = urlparse(raw).netloc
    raw = raw.split("@")[-1].split(":")[0].strip(".")
    return raw[4:] if raw.startswith("www.") else raw


def data_quality_score(lead: dict) -> tuple[int, list[str]]:
    score = 100
    issues: list[str] = []
    phones = [normalize_phone(x) for x in lead.get("phones", [])]
    if lead.get("phones") and not any(phones):
        score -= 25; issues.append("телефоны не прошли нормализацию")
    emails = [normalize_email(x) for x in lead.get("emails", [])]
    if lead.get("emails") and not any(emails):
        score -= 15; issues.append("email выглядят некорректно")
    if not lead.get("company") and not lead.get("title"):
        score -= 15; issues.append("нет понятного названия компании")
    if not lead.get("city"):
        score -= 8; issues.append("город не определён")
    if not lead.get("niche") or lead.get("niche") == "другое":
        score -= 8; issues.append("ниша определена слабо")
    return max(0, score), issues
