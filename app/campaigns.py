from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from typing import Any

from .db import connect, create_campaign, get_campaign, add_campaign_leads
from .extract import NICHES

# Human-facing campaign labels are broader than the internal classifier labels.
# Keep the mapping explicit so a campaign never relies on accidental substring matches.
NICHE_ALIASES: dict[str, str] = {
    "строительство": "строительство",
    "стройка": "строительство",
    "ремонт": "строительство",
    "ремонт и строительство": "строительство",
    "медицина": "медицина",
    "стоматология": "медицина",
    "стоматологии": "медицина",
    "клиники": "медицина",
    "недвижимость": "недвижимость",
    "риелторы": "недвижимость",
    "производство": "производство",
    "заводы": "производство",
    "мебель": "мебель",
    "авто": "авто",
    "автосервис": "авто",
    "автосервисы": "авто",
    "юристы": "юристы",
    "юридические услуги": "юристы",
    "логистика": "логистика",
    "грузоперевозки": "логистика",
    "образование": "образование",
    "школы": "образование",
    "курсы": "образование",
    "туризм": "туризм/отели",
    "отели": "туризм/отели",
    "гостиницы": "туризм/отели",
    "туризм/отели": "туризм/отели",
    "оборудование": "оборудование",
    "окна": "окна/двери",
    "двери": "окна/двери",
    "окна/двери": "окна/двери",
    "красота": "красота",
    "салоны красоты": "красота",
    "бухгалтерия": "бухгалтерия",
    "торговля": "опт/торговля",
    "опт": "опт/торговля",
    "опт/торговля": "опт/торговля",
}


def canonical_niche(value: str) -> str:
    raw = " ".join(str(value or "").strip().lower().split())
    if not raw:
        return ""
    if raw in NICHE_ALIASES:
        return NICHE_ALIASES[raw]
    # Internal labels themselves are valid canonical labels.
    if raw in NICHES:
        return raw
    # Conservative fuzzy aliasing for hand-entered values. First support a unique
    # prefix (e.g. "мед" -> "медицина") because older API/tests and some users
    # enter abbreviated categories. Ambiguous prefixes are intentionally rejected.
    if len(raw) >= 3:
        candidates = {
            canonical for alias, canonical in NICHE_ALIASES.items()
            if alias.startswith(raw) or raw.startswith(alias)
        }
        candidates.update({name for name in NICHES if name.startswith(raw) or raw.startswith(name)})
        if len(candidates) == 1:
            return next(iter(candidates))
    # Otherwise only accept an unmistakable contained alias; never map unrelated
    # categories just because a short generic fragment happens to match.
    for alias, canonical in sorted(NICHE_ALIASES.items(), key=lambda x: len(x[0]), reverse=True):
        if len(alias) >= 4 and alias in raw:
            return canonical
    return raw


def _row_value(row: Any, key: str, default: Any = "") -> Any:
    try:
        return row[key]
    except Exception:
        try:
            return row.get(key, default)
        except Exception:
            return default


def _json_obj(raw: Any, default: Any) -> Any:
    try:
        return json.loads(raw or json.dumps(default, ensure_ascii=False)) if isinstance(raw, str) else (raw if raw is not None else default)
    except Exception:
        return default


@dataclass
class CampaignFilters:
    niches: tuple[str, ...] = ()
    cities: tuple[str, ...] = ()
    regions: tuple[str, ...] = ()
    tlds: tuple[str, ...] = ()
    min_lead_score: int = 0
    min_need_score: int = 35
    min_money_score: int = 30
    min_contact_score: int = 40
    min_alive_score: int = 35
    min_niche_confidence: int = 40
    strict_niche: bool = True
    has_phone: bool = True
    has_email: bool | None = None
    has_messenger: bool | None = None
    require_https: bool | None = None
    statuses: tuple[str, ...] = ()
    include_keywords: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "CampaignFilters":
        data = dict(data or {})
        for key in ("niches", "cities", "regions", "tlds", "statuses", "include_keywords", "exclude_keywords"):
            value = data.get(key, ())
            if isinstance(value, str):
                value = tuple(x.strip() for x in value.split(",") if x.strip())
            data[key] = tuple(value or ())
        # UI <=3.0.5 saved ["new"] even though CRM status is not a prospecting
        # criterion. Treat that exact legacy value as no status restriction.
        if data.get("statuses") == ("new",) and not data.get("legacy_status_filter"):
            data["statuses"] = ()
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for key, value in list(d.items()):
            if isinstance(value, tuple):
                d[key] = list(value)
        return d


def evaluate_row(row: Any, f: CampaignFilters) -> tuple[bool, str]:
    """Return campaign membership and a human-readable rejection/match reason.

    Important product rule: campaign membership is independent of batch visibility,
    whether a lead was shown before, and its CRM status. A campaign is a filtered
    view of *all successfully analysed sites in its runs*.
    """
    if _row_value(row, "error"):
        return False, "ошибка анализа"

    if f.tlds:
        domain = str(_row_value(row, "domain", "") or "").lower().strip(".")
        website_status = str(_row_value(row, "website_status", "has_website") or "has_website")
        normalized_tlds = []
        for raw_tld in f.tlds:
            tld = str(raw_tld or "").lower().lstrip(".")
            try:
                tld = tld.encode("idna").decode("ascii")
            except Exception:
                pass
            if tld:
                normalized_tlds.append(tld)
        if website_status != "no_website" and normalized_tlds and not any(domain.endswith("." + tld) for tld in normalized_tlds):
            return False, "доменная зона не входит в рынок кампании"

    score = int(_row_value(row, "rank_score", 0) or 0)
    if score < int(f.min_lead_score):
        return False, f"оценка лида {score} ниже порога {int(f.min_lead_score)}"

    for field, label, min_value in (
        ("need_score", "потребность", f.min_need_score),
        ("money_score", "бюджет", f.min_money_score),
        ("contact_score", "контакты", f.min_contact_score),
        ("alive_score", "активность сайта", f.min_alive_score),
    ):
        value = int(_row_value(row, field, 0) or 0)
        if value < int(min_value):
            return False, f"{label}: {value}, порог {int(min_value)}"

    phones = _json_obj(_row_value(row, "phones_json", "[]"), [])
    emails = _json_obj(_row_value(row, "emails_json", "[]"), [])
    messengers = sum(len(_json_obj(_row_value(row, k, "[]"), [])) for k in ("telegram_json", "vk_json", "max_json"))
    if f.has_phone and not phones:
        return False, "нет телефона"
    if f.has_email is True and not emails:
        return False, "нет электронной почты"
    if f.has_email is False and emails:
        return False, "электронная почта исключена фильтром"
    if f.has_messenger is True and not messengers:
        return False, "нет мессенджера"
    if f.has_messenger is False and messengers:
        return False, "мессенджер исключён фильтром"

    blob = " ".join(str(_row_value(row, k, "") or "") for k in (
        "domain", "title", "h1", "company", "description", "niche", "city"
    )).lower()

    if f.niches:
        wanted = {canonical_niche(x) for x in f.niches if canonical_niche(x)}
        actual = canonical_niche(str(_row_value(row, "niche", "") or ""))
        features = _json_obj(_row_value(row, "features_json", "{}"), {})
        confidence = int((features or {}).get("niche_confidence", 0) or 0)

        if f.strict_niche:
            if actual not in wanted:
                return False, f"ниша «{actual or 'не определена'}» не совпадает с кампанией"
            if confidence and confidence < int(f.min_niche_confidence):
                return False, f"низкая уверенность ниши: {confidence}%"
        else:
            # Relaxed mode allows adjacent/textual evidence, but still requires
            # positive evidence for one of the requested categories.
            exact = actual in wanted
            evidence = False
            if not exact:
                for target in wanted:
                    words = NICHES.get(target, ())
                    title_h1 = " ".join(str(_row_value(row, k, "") or "") for k in ("title", "h1", "company")).lower()
                    strong_hits = sum(1 for w in words if w in title_h1)
                    body_hits = sum(1 for w in words if w in blob)
                    if strong_hits >= 1 or body_hits >= 2:
                        evidence = True
                        break
            if not (exact or evidence):
                return False, f"нет подтверждения ниши «{', '.join(sorted(wanted))}»"

    if f.cities:
        actual_city = str(_row_value(row, "city", "") or "").lower()
        if not any(c.lower() in actual_city for c in f.cities):
            return False, f"город «{actual_city or 'не определён'}» не совпадает"

    if f.regions:
        if not any(r.lower() in blob for r in f.regions):
            return False, "регион не найден на сайте"

    if f.statuses and str(_row_value(row, "status", "new") or "new") not in f.statuses:
        return False, "этап воронки не подходит"
    if f.include_keywords and not any(x.lower() in blob for x in f.include_keywords):
        return False, "нет обязательных ключевых слов"
    if f.exclude_keywords and any(x.lower() in blob for x in f.exclude_keywords):
        return False, "найдено исключающее ключевое слово"

    final_url = str(_row_value(row, "final_url", "") or "").lower()
    if f.require_https is True and not final_url.startswith("https://"):
        return False, "нет HTTPS"
    if f.require_https is False and final_url.startswith("https://"):
        return False, "HTTPS исключён фильтром"

    return True, "подходит под фильтры кампании"


def row_matches(row: Any, f: CampaignFilters) -> bool:
    return evaluate_row(row, f)[0]


def materialize_campaign(campaign_id: int, run_id: int | None = None) -> int:
    con = connect()
    try:
        campaign = get_campaign(con, campaign_id)
        if not campaign:
            raise ValueError("campaign not found")
        f = CampaignFilters.from_dict(json.loads(campaign["filters_json"] or "{}"))
        sql = "SELECT rowid AS id,* FROM leads WHERE error IS NULL"
        params: list[Any] = []
        if run_id is not None:
            sql += " AND last_run_id=?"
            params.append(run_id)
        sql += " ORDER BY rank_score DESC"
        rows = [r for r in con.execute(sql, params).fetchall() if row_matches(r, f)]
        return add_campaign_leads(con, campaign_id, (r["domain"] for r in rows))
    finally:
        con.close()


def create_named_campaign(name: str, filters: CampaignFilters | None = None, owner_user_id: str | None = None,
                          target_limit: int = 5000) -> int:
    con = connect()
    try:
        return create_campaign(con, name, (filters or CampaignFilters()).to_dict(), owner_user_id, target_limit)
    finally:
        con.close()
