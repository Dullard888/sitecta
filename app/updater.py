from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import serialization

from .config import settings
from .license_client import app_version, require_license


def _verify_manifest(data: dict) -> None:
    if not data.get("available"):
        return
    payload = f"{data['version']}|{data['download_url']}|{data['sha256']}|{data['channel']}".encode()
    pub = serialization.load_pem_public_key(settings.license_public_key_file.read_bytes())
    try:
        pub.verify(bytes.fromhex(data["signature"]), payload)  # type: ignore[attr-defined]
    except Exception as exc:
        raise RuntimeError("Update manifest signature invalid") from exc


def _version_tuple(value: str) -> tuple[int, ...]:
    import re
    nums = [int(x) for x in re.findall(r"\d+", value or "")[:4]]
    return tuple(nums or [0])


async def check_update() -> dict:
    # Update delivery is also an entitlement endpoint: a revoked copy should not be
    # able to use the official signed update channel indefinitely.
    await require_license("updates")
    async with httpx.AsyncClient(timeout=12) as c:
        r = await c.get(f"{settings.license_server_url}/v1/updates/latest", params={"channel": settings.update_channel})
        r.raise_for_status(); data = r.json()
    _verify_manifest(data)
    if not data.get("available"):
        return {"available": False}
    data["current_version"] = app_version()
    data["is_newer"] = _version_tuple(str(data.get("version"))) > _version_tuple(app_version())
    return data


async def download_update(manifest: dict) -> Path:
    await require_license("updates")
    _verify_manifest(manifest)
    expected = manifest["sha256"].lower()
    fd, tmp_name = tempfile.mkstemp(suffix=".exe", prefix="sitecta_update_"); os.close(fd)
    path = Path(tmp_name); h = hashlib.sha256()
    async with httpx.AsyncClient(timeout=None, follow_redirects=True) as c:
        async with c.stream("GET", manifest["download_url"]) as r:
            r.raise_for_status()
            with path.open("wb") as fh:
                async for chunk in r.aiter_bytes(): fh.write(chunk); h.update(chunk)
    if h.hexdigest().lower() != expected:
        path.unlink(missing_ok=True); raise RuntimeError("Update SHA256 mismatch")
    return path


def backup_state() -> Path:
    """Crash-safe pre-update backup of user state, not the large disposable pools."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = settings.backups_dir / f"before_update_{stamp}"
    dest.mkdir(parents=True, exist_ok=True)

    if settings.db_path.exists():
        src = sqlite3.connect(settings.db_path, timeout=30)
        dst = sqlite3.connect(dest / "leads.sqlite3")
        try:
            src.backup(dst)
        finally:
            dst.close(); src.close()

    for name in (".env", "VERSION.txt"):
        src = settings.root / name
        if src.exists():
            shutil.copy2(src, dest / src.name)

    runtime = dest / "runtime"
    runtime.mkdir(exist_ok=True)
    # Activation/device identity and cursors are small and important. Domain pools,
    # screenshots and exports are intentionally not duplicated on every update.
    for src in (
        settings.license_lease_cache,
        settings.license_installation_file,
        settings.license_device_key,
    ):
        if src.exists():
            shutil.copy2(src, runtime / src.name)
    for src in settings.data_dir.glob("*.cursor.json"):
        shutil.copy2(src, runtime / src.name)
    for src in settings.data_dir.glob("*.grant.json"):
        shutil.copy2(src, runtime / src.name)

    # Keep the newest ten automatic update backups.
    all_backups = sorted(settings.backups_dir.glob("before_update_*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in all_backups[10:]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def launch_installer(path: Path, *, create_backup: bool = True) -> Path | None:
    backup = backup_state() if create_backup else None
    subprocess.Popen([str(path), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"], close_fds=True)
    return backup
