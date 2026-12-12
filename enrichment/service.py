from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from app.db import connect
from app.phone_validation import filter_phones
from sources.base import LeadCandidate
from .normalizer import DomainNormalizer, normalize_email, normalize_phone
from .resolver import EntityResolver


@dataclass(frozen=True)
class EnrichmentResult:
    domain: str
    created: bool
    merged_by: str
    has_website: bool


def _synthetic_domain(candidate: LeadCandidate) -> str:
    raw = "|".join((candidate.provider, candidate.provider_id, candidate.name.casefold(), candidate.address.casefold()))
    return "nosite-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20] + ".invalid"


class EnrichmentService:
    def __init__(self, resolver: EntityResolver | None = None):
        self.resolver = resolver or EntityResolver()

    def persist(self, candidate: LeadCandidate, campaign_id: int | None = None) -> EnrichmentResult:
        normalized = DomainNormalizer.normalize(candidate.website)
        identity = self.resolver.resolve(candidate)
        domain = identity.domain or (normalized.ascii_domain if normalized else _synthetic_domain(candidate))
        emails = list(dict.fromkeys(x for x in (normalize_email(e) for e in candidate.emails) if x))
        has_website = normalized is not None
        con = connect()
        try:
            market = ""
            tlds: list[str] = []
            if campaign_id is not None:
                campaign = con.execute("SELECT filters_json FROM campaigns WHERE id=?", (int(campaign_id),)).fetchone()
                if campaign:
                    try:
                        filters = json.loads(campaign["filters_json"] or "{}")
                    except Exception:
                        filters = {}
                    market = str(filters.get("market") or "")
                    tlds = [str(x) for x in (filters.get("tlds") or [])]
            phones = filter_phones(
                candidate.phones,
                domain=(normalized.ascii_domain if normalized else ""),
                market=market,
                tlds=tlds,
            )
            existed = con.execute("SELECT 1 FROM leads WHERE domain=?", (domain,)).fetchone() is not None
            con.execute(
                """INSERT INTO leads(
                       domain,lead_key,normalized_domain,final_url,company,city,niche,address,
                       latitude,longitude,rating,review_count,website_status,source_summary,
                       phones_json,emails_json,telegram_json,max_json,status,error
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)
                   ON CONFLICT(domain) DO UPDATE SET
                       company=COALESCE(NULLIF(excluded.company,''),leads.company),
                       city=COALESCE(NULLIF(excluded.city,''),leads.city),
                       niche=COALESCE(NULLIF(excluded.niche,''),leads.niche),
                       address=COALESCE(NULLIF(excluded.address,''),leads.address),
                       final_url=COALESCE(excluded.final_url,leads.final_url),
                       normalized_domain=COALESCE(excluded.normalized_domain,leads.normalized_domain),
                       latitude=COALESCE(excluded.latitude,leads.latitude),longitude=COALESCE(excluded.longitude,leads.longitude),
                       rating=COALESCE(excluded.rating,leads.rating),review_count=COALESCE(excluded.review_count,leads.review_count),
                       website_status=CASE WHEN excluded.website_status='has_website' THEN 'has_website' ELSE leads.website_status END,
                       source_summary=excluded.source_summary,
                       phones_json=CASE WHEN excluded.phones_json!='[]' THEN excluded.phones_json ELSE leads.phones_json END,
                       emails_json=CASE WHEN excluded.emails_json!='[]' THEN excluded.emails_json ELSE leads.emails_json END""",
                (
                    domain, domain, normalized.ascii_domain if normalized else None,
                    normalized.normalized_url if normalized else None, candidate.name, candidate.city,
                    (candidate.categories[0] if candidate.categories else ""), candidate.address,
                    candidate.latitude, candidate.longitude, candidate.rating, candidate.review_count,
                    "has_website" if has_website else "no_website", candidate.provider,
                    json.dumps(phones, ensure_ascii=False), json.dumps(emails, ensure_ascii=False),
                    json.dumps(candidate.telegram, ensure_ascii=False), json.dumps(candidate.max_messenger, ensure_ascii=False),
                    "NEW",
                ),
            )
            for kind, values, normalizer in (
                ("phone", phones, normalize_phone), ("email", candidate.emails, normalize_email),
                ("telegram", candidate.telegram, str), ("max", candidate.max_messenger, str),
            ):
                legacy_kind = {"phone": "phones", "email": "emails"}.get(kind, kind)
                for raw in values:
                    value = normalizer(raw).strip()
                    if not value:
                        continue
                    con.execute(
                        """INSERT OR IGNORE INTO contacts(lead_domain,kind,value,normalized_value,source_provider,verified_at)
                           VALUES(?,?,?,?,?,?)""",
                        (domain, kind, str(raw).strip(), value, candidate.provider, datetime.now(timezone.utc).isoformat()),
                    )
                    con.execute(
                        "INSERT OR IGNORE INTO lead_contacts(domain,kind,value) VALUES(?,?,?)",
                        (domain, legacy_kind, value),
                    )
            con.execute(
                """INSERT INTO lead_sources(domain,campaign_id,provider,provider_id,source_url,payload_json,verified_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(provider,provider_id) DO UPDATE SET domain=excluded.domain,
                       campaign_id=COALESCE(excluded.campaign_id,lead_sources.campaign_id),
                       source_url=excluded.source_url,payload_json=excluded.payload_json,verified_at=excluded.verified_at""",
                (domain, campaign_id, candidate.provider, candidate.provider_id or domain, candidate.source_url,
                 json.dumps(candidate.source_payload, ensure_ascii=False), datetime.now(timezone.utc).isoformat()),
            )
            if normalized:
                con.execute(
                    "INSERT OR IGNORE INTO domains(lead_domain,raw_value,unicode_domain,ascii_domain,normalized_url) VALUES(?,?,?,?,?)",
                    (domain, candidate.website, normalized.unicode_domain, normalized.ascii_domain, normalized.normalized_url),
                )
            if candidate.rating is not None or candidate.review_count is not None:
                con.execute(
                    """INSERT INTO ratings(lead_domain,provider,rating,review_count,source_url)
                       VALUES(?,?,?,?,?) ON CONFLICT(lead_domain,provider) DO UPDATE SET
                       rating=excluded.rating,review_count=excluded.review_count,source_url=excluded.source_url,
                       verified_at=CURRENT_TIMESTAMP""",
                    (domain, candidate.provider, candidate.rating, candidate.review_count, candidate.source_url),
                )
            if campaign_id is not None:
                con.execute("INSERT OR IGNORE INTO campaign_leads(campaign_id,domain) VALUES(?,?)", (campaign_id, domain))
            con.commit()
            return EnrichmentResult(domain, not existed, identity.reason, has_website)
        finally:
            con.close()
