from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import subprocess
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .config import settings


def _windows_machine_guid() -> str:
    if os.name != "nt":
        return ""
    try:
        out = subprocess.check_output(
            ["reg", "query", r"HKLM\SOFTWARE\Microsoft\Cryptography", "/v", "MachineGuid"],
            text=True, stderr=subprocess.DEVNULL, timeout=4,
        )
        return out.strip().split()[-1]
    except Exception:
        return ""


def machine_fingerprint() -> str:
    parts = [platform.system(), platform.machine(), platform.node(), _windows_machine_guid()]
    try:
        parts.append(hex(uuid.getnode()))
    except Exception:
        pass
    raw = "|".join(x for x in parts if x).encode("utf-8", errors="ignore")
    return hashlib.sha256(raw).hexdigest()


def ensure_device_key(path: Path | None = None) -> Ed25519PrivateKey:
    path = path or settings.license_device_key
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return serialization.load_pem_private_key(path.read_bytes(), password=None)  # type: ignore[return-value]
    key = Ed25519PrivateKey.generate()
    data = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    try:
        if os.name != "nt":
            os.chmod(tmp, 0o600)
    except Exception:
        pass
    tmp.replace(path)
    return key


def public_key_b64(private_key: Ed25519PrivateKey) -> str:
    raw = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return base64.b64encode(raw).decode("ascii")


def sign_b64(private_key: Ed25519PrivateKey, payload: bytes) -> str:
    return base64.b64encode(private_key.sign(payload)).decode("ascii")


def verify_device_signature(public_key_b64: str, payload: bytes, signature_b64: str) -> bool:
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        pub.verify(base64.b64decode(signature_b64), payload)
        return True
    except Exception:
        return False
