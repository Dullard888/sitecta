from __future__ import annotations

import math
from dataclasses import dataclass

from app.db import connect
from sources.base import LeadCandidate
from .normalizer import DomainNormalizer, normalize_phone


@dataclass(frozen=True)
class IdentityEvidence:
    domain: str | None
    reason: str
    confidence: float


class EntityResolver:
    """Resolve the same business across APIs without guessing on weak evidence."""

    def resolve(self, candidate: LeadCandidate) -> IdentityEvidence:
        con = connect()
        try:
            if candidate.provider_id:
                row = con.execute(
                    "SELECT domain FROM lead_sources WHERE provider=? AND provider_id=?",
                    (candidate.provider, candidate.provider_id),
                ).fetchone()
                if row:
                    return IdentityEvidence(str(row[0]), "идентификатор провайдера", 1.0)

            normalized = DomainNormalizer.normalize(candidate.website)
            if normalized:
                row = con.execute(
                    "SELECT domain FROM leads WHERE domain=? OR normalized_domain=? LIMIT 1",
                    (normalized.ascii_domain, normalized.ascii_domain),
                ).fetchone()
                if row:
                    return IdentityEvidence(str(row[0]), "домен", 1.0)

            for phone in candidate.phones:
                value = normalize_phone(phone)
                if not value:
                    continue
                row = con.execute(
                    """SELECT lead_domain FROM contacts WHERE kind='phone' AND normalized_value=?
                       UNION SELECT domain FROM lead_contacts WHERE kind='phones' AND
                           REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(value,' ',''),'-',''),'(',''),')',''),'+','') LIKE ?
                       LIMIT 1""",
                    (value, "%" + value.lstrip("+")[-10:]),
                ).fetchone()
                if row:
                    return IdentityEvidence(str(row[0]), "телефон", 0.98)

            name = " ".join(candidate.name.casefold().split())
            address = " ".join(candidate.address.casefold().split())
            if name and address:
                row = con.execute(
                    "SELECT domain FROM leads WHERE lower(trim(company))=? AND lower(trim(address))=? LIMIT 1",
                    (name, address),
                ).fetchone()
                if row:
                    return IdentityEvidence(str(row[0]), "название и адрес", 0.93)

            if candidate.latitude is not None and candidate.longitude is not None and name:
                rows = con.execute(
                    "SELECT domain,company,latitude,longitude FROM leads WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
                ).fetchall()
                for row in rows:
                    if " ".join(str(row["company"] or "").casefold().split()) != name:
                        continue
                    distance = math.hypot(float(row["latitude"]) - candidate.latitude, float(row["longitude"]) - candidate.longitude)
                    if distance <= 0.0015:
                        return IdentityEvidence(str(row["domain"]), "название и координаты", 0.90)
            return IdentityEvidence(None, "совпадений не найдено", 0.0)
        finally:
            con.close()
