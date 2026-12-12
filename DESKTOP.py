from __future__ import annotations

# This bootstrap deliberately has a stdlib-only fallback.  Even if an old
# hotfix is missing app/runtime_guard.py, DESKTOP.py can still escape the
# legacy .licensevenv instead of dying on an import error.
import os
import subprocess
import sys
from pathlib import Path


def _bootstrap_client_interpreter() -> None:
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return

    try:
        from app.runtime_guard import ensure_client_interpreter
    except ModuleNotFoundError as exc:
        # Only recover the guard itself.  A missing dependency later should
        # still be reported normally.
        if exc.name not in {"app.runtime_guard", "runtime_guard"}:
            raise

        current = Path(sys.executable)
        if not any(part.lower() == ".licensevenv" for part in current.parts):
            return

        root = Path(__file__).resolve().parent
        target = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not target.exists():
            raise RuntimeError(
                "Sitecta запущен через старый .licensevenv, а .venv не найден. "
                "Запусти RUN_DESKTOP.bat или install_windows.bat один раз."
            ) from exc

        completed = subprocess.run([str(target), str(Path(__file__).resolve()), *sys.argv[1:]], cwd=str(root))
        raise SystemExit(completed.returncode)
    else:
        ensure_client_interpreter(__file__)


_bootstrap_client_interpreter()

if '--investor-demo' in sys.argv:
    os.environ['SITECTA_INVESTOR_DEMO']='1'

def _write_boot_log(message: str) -> None:
    try:
        root = Path(__file__).resolve().parent
        log = (root / 'investor_demo' if os.getenv('SITECTA_INVESTOR_DEMO')=='1' else root) / 'data' / 'ui_boot.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(message.rstrip() + "\n")
            fh.flush()
    except Exception:
        pass

os.environ.setdefault("PYTHONFAULTHANDLER", "1")
_write_boot_log(f"desktop:start python={sys.version.split()[0]} exe={sys.executable}")
_write_boot_log("desktop:import-ui-start")
from ui.app import main
_write_boot_log("desktop:import-ui-ok")


if __name__ == "__main__":
    raise SystemExit(main())
