"""Entry point for the packaged desktop build (PyInstaller freezes this file).

Runs the same FastAPI app the repo does, but from inside a one-file binary:
  - the HUD is read from the bundle (web/dist next to this module),
  - the SQLite library lives in the user's data folder, never inside the install
    directory, so upgrading the app cannot wipe her memory,
  - the port is fixed so the desktop shell knows where to look.

Nothing here is desktop-only: `python scripts/ella_server.py` runs the exact
same server a source checkout does, which is how this file is tested.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

PORT = int(os.environ.get("ELLA_PORT", "7317"))


def bundle_root() -> Path:
    """Where the read-only app files live: the unpack dir when frozen."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """Writable per-user folder for the library and logs."""
    override = os.environ.get("ELLA_DATA")
    if override:
        return Path(override)
    home = Path.home()
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        return base / "ELLA"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "ELLA"
    base = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    return base / "ELLA"


def main() -> int:
    # A windowed freeze has no console, so sys.stdout/stderr are None and the
    # first print (or uvicorn's log handler writing to stderr) would raise and
    # the backend would die before the window could reach it.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))

    root = bundle_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    data = data_dir()
    data.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("ELLA_DB", str(data / "ella.db"))

    import uvicorn  # imported late: the frozen build resolves packages at runtime

    from server.app import app

    print(f"[ella] library {os.environ['ELLA_DB']}")
    print(f"[ella] hud http://127.0.0.1:{PORT}/hud")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="info", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
