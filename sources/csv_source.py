from __future__ import annotations

import csv
from collections.abc import AsyncIterator
from pathlib import Path

from .base import DiscoveryQuery, LeadCandidate, SourceError


class CSVSource:
    name = "csv"

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def is_available(self) -> bool:
        return self.path.is_file()

    async def discover(self, query: DiscoveryQuery) -> AsyncIterator[LeadCandidate]:
        if not self.is_available():
            raise SourceError(f"CSV-файл не найден: {self.path}")
        with self.path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for index, row in enumerate(reader):
                if index >= query.limit:
                    break
                phone_blob = row.get("phones") or row.get("phone") or row.get("телефон") or ""
                email_blob = row.get("emails") or row.get("email") or row.get("почта") or ""
                yield LeadCandidate(
                    name=(row.get("name") or row.get("company") or row.get("компания") or "Без названия").strip(),
                    provider=self.name,
                    provider_id=(row.get("id") or f"row-{index + 2}").strip(),
                    website=(row.get("website") or row.get("domain") or row.get("сайт") or "").strip(),
                    phones=[x.strip() for x in phone_blob.replace(";", ",").split(",") if x.strip()],
                    emails=[x.strip() for x in email_blob.replace(";", ",").split(",") if x.strip()],
                    address=(row.get("address") or row.get("адрес") or "").strip(),
                    city=(row.get("city") or row.get("город") or "").strip(),
                    source_payload=dict(row),
                )
