from __future__ import annotations

import re
from collections.abc import Iterable

# Markets that Sitecta exposes in the campaign wizard today.  The validator is
# intentionally conservative for country-specific campaigns: a suspicious
# number is less useful than a false contact that reaches the wrong country.
_TLD_MARKETS = {
    "ru": "RU", "xn--p1ai": "RU", "рф": "RU", "su": "RU",
    "kz": "KZ", "by": "BY", "uz": "UZ", "kg": "KG", "am": "AM",
}
_SUPPORTED = {"RU", "KZ", "BY", "UZ", "KG", "AM"}


def _digits(value: str) -> str:
    return re.sub(r"\D", "", str(value or ""))


def normalize_e164(value: str) -> str:
    """Best-effort E.164 normalization without adding a heavy dependency."""
    raw = str(value or "").strip()
    digits = _digits(raw)
    if not digits:
        return ""

    # Russian domestic notation 8 XXX XXX-XX-XX.
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]

    # Do not turn arbitrary local numbers into international numbers.  External
    # providers generally return a country code, while page extraction has its
    # own +7/8 patterns.
    if len(digits) < 8 or len(digits) > 15 or digits.startswith("0"):
        return ""
    return "+" + digits


def market_from_tlds(tlds: Iterable[str] | None) -> str:
    markets: set[str] = set()
    for raw in tlds or ():
        tld = str(raw or "").strip().lower().lstrip(".")
        if not tld:
            continue
        try:
            tld = tld.encode("idna").decode("ascii")
        except Exception:
            pass
        market = _TLD_MARKETS.get(tld)
        if market:
            markets.add(market)
    return next(iter(markets)) if len(markets) == 1 else ""


def market_from_domain(domain: str) -> str:
    host = str(domain or "").strip().lower().rstrip(".")
    if "." not in host:
        return ""
    return _TLD_MARKETS.get(host.rsplit(".", 1)[-1], "")


def _campaign_market(value: str) -> str:
    text = str(value or "").strip().casefold()
    aliases = {
        "россия": "RU", "russia": "RU", "ru": "RU",
        "казахстан": "KZ", "kz": "KZ",
        "беларусь": "BY", "by": "BY",
        "узбекистан": "UZ", "uz": "UZ",
        "кыргызстан": "KG", "киргизия": "KG", "kg": "KG",
        "армения": "AM", "am": "AM",
    }
    return aliases.get(text, "")


def _valid_for_market(phone: str, market: str) -> bool:
    digits = phone.lstrip("+")
    if market == "RU":
        # Russia uses +7 with ten national digits.  Russian fixed/mobile/toll-free
        # ranges start with 3, 4, 8 or 9.  +76/+77 are Kazakhstan; +70/+71 are not
        # Russian ranges and are a common false-positive pattern on scraped pages.
        return len(digits) == 11 and digits.startswith("7") and digits[1] in "3489"
    if market == "KZ":
        return len(digits) == 11 and digits.startswith("7") and digits[1] in "67"
    if market == "BY":
        return len(digits) == 12 and digits.startswith("375")
    if market == "UZ":
        return len(digits) == 12 and digits.startswith("998")
    if market == "KG":
        return len(digits) == 12 and digits.startswith("996")
    if market == "AM":
        return len(digits) == 11 and digits.startswith("374")
    return 8 <= len(digits) <= 15


def phone_is_valid(
    value: str,
    *,
    domain: str = "",
    market: str = "",
    tlds: Iterable[str] | None = None,
) -> bool:
    phone = normalize_e164(value)
    if not phone:
        return False

    explicit = _campaign_market(market)
    inferred = explicit or market_from_tlds(tlds) or market_from_domain(domain)
    if inferred:
        return _valid_for_market(phone, inferred)

    # For mixed CIS campaigns accept any supported market.  For truly
    # international domains fall back to ordinary E.164 length validation.
    if str(market or "").strip().casefold() == "снг":
        return any(_valid_for_market(phone, item) for item in _SUPPORTED)
    return _valid_for_market(phone, "")


def filter_phones(
    values: Iterable[str] | None,
    *,
    domain: str = "",
    market: str = "",
    tlds: Iterable[str] | None = None,
) -> list[str]:
    result: list[str] = []
    for raw in values or ():
        phone = normalize_e164(raw)
        if phone and phone not in result and phone_is_valid(phone, domain=domain, market=market, tlds=tlds):
            result.append(phone)
    return result
