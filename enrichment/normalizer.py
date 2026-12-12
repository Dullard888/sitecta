from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from app.phone_validation import normalize_e164


_HOST_RE = re.compile(r"^[a-z0-9.-]+$", re.I)


@dataclass(frozen=True)
class NormalizedDomain:
    raw: str
    unicode_domain: str
    ascii_domain: str
    normalized_url: str


class DomainNormalizer:
    """Normalize arbitrary TLDs, Unicode/IDN hosts and URL-shaped input."""

    @staticmethod
    def normalize(value: str) -> NormalizedDomain | None:
        raw = str(value or "").strip()
        if not raw:
            return None
        candidate = raw if "://" in raw else "https://" + raw
        try:
            parsed = urlsplit(candidate)
            host = (parsed.hostname or "").strip().strip(".").lower()
            if not host or " " in host or "." not in host:
                return None
            ascii_host = host.encode("idna").decode("ascii").lower()
            if not _HOST_RE.fullmatch(ascii_host):
                return None
            unicode_host = ascii_host.encode("ascii").decode("idna").lower()
            port = f":{parsed.port}" if parsed.port else ""
            path = parsed.path or "/"
            normalized_url = urlunsplit((parsed.scheme.lower() or "https", ascii_host + port, path, parsed.query, ""))
            return NormalizedDomain(raw, unicode_host, ascii_host, normalized_url)
        except (UnicodeError, ValueError):
            return None


def normalize_phone(value: str) -> str:
    return normalize_e164(value)


def normalize_email(value: str) -> str:
    return str(value or "").strip().casefold()
