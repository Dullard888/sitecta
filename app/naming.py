from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse


def site_slug(domain_or_url: str) -> str:
    """Windows-safe human filename based on the registrable site label."""
    raw = (domain_or_url or "").strip()
    if "://" in raw:
        raw = urlparse(raw).netloc or raw
    raw = raw.split("@")[-1].split(":")[0].strip().strip(".").lower()
    if raw.startswith("www."):
        raw = raw[4:]

    known_suffixes = (
        ".ru", ".рф", ".su", ".kz", ".by", ".uz", ".kg", ".am",
        ".com", ".net", ".org", ".io", ".ai", ".dev", ".app",
    )
    for suffix in known_suffixes:
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]
            break

    # Dots inside a subdomain are not useful in the filename; keep Unicode letters.
    raw = raw.replace(".", "_")
    raw = re.sub(r"[<>:\"/\\|?*\x00-\x1f]+", "_", raw)
    raw = re.sub(r"\s+", "_", raw)
    raw = re.sub(r"_+", "_", raw).strip(" ._-")
    if not raw:
        raw = "site"
    # Leave room for suffixes like _desktop.png on Windows paths.
    return raw[:96]


def safe_stem(domain_or_url: str) -> str:
    """Backward-compatible public filename helper.

    Older commercial/UI modules imported ``safe_stem`` while the filename
    refactor renamed the implementation to ``site_slug``.  Keep one canonical
    implementation and expose the old public name so mixed-version hotfixes
    cannot break at import time.
    """
    return site_slug(domain_or_url)


def renamed_media_path(path: str | Path, domain: str, kind: str) -> Path:
    p = Path(path)
    return p.with_name(f"{site_slug(domain)}_{kind}{p.suffix.lower() or '.png'}")
