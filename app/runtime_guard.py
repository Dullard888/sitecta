from __future__ import annotations

"""Source-run interpreter guard for Sitecta.

Older test builds created a dedicated ``.licensevenv`` for the local license
server. PyCharm can keep that interpreter selected even after the application
moves to the shared ``.venv``. The desktop/client dependencies (PySide6,
httpx, aiogram, Playwright, ...) live in ``.venv``.

This module uses stdlib only so it can run even from the legacy environment.
"""

import os
import subprocess
import sys
from pathlib import Path


def _is_legacy_license_env(executable: Path) -> bool:
    return any(part.lower() == ".licensevenv" for part in executable.parts)


def _client_python(root: Path) -> Path:
    if os.name == "nt":
        return root / ".venv" / "Scripts" / "python.exe"
    return root / ".venv" / "bin" / "python"


def _same_executable(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return str(a).lower() == str(b).lower()


def ensure_client_interpreter(script_file: str | Path) -> None:
    """Relaunch a source entry point through the project's shared ``.venv``.

    Packaged builds are untouched. Normal source runs already using ``.venv``
    are untouched. A legacy ``.licensevenv`` run is transparently restarted
    through the correct interpreter when it exists.
    """
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return

    current = Path(sys.executable)
    script = Path(script_file).resolve()
    root = script.parent
    target = _client_python(root)

    if not _is_legacy_license_env(current):
        return

    if not target.exists():
        raise RuntimeError(
            "Sitecta запущен через устаревший .licensevenv, но .venv ещё не создан.\n"
            "Запусти install_windows.bat (или RUN_DESKTOP.bat) один раз, затем повтори запуск."
        )

    if _same_executable(current, target):
        return

    cmd = [str(target), str(script), *sys.argv[1:]]
    completed = subprocess.run(cmd, cwd=str(root))
    raise SystemExit(completed.returncode)
