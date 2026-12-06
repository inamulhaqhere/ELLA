# PyInstaller spec: freeze the ELLA backend into one file for the desktop build.
#
# The frozen binary carries the FastAPI app and the built HUD (web/dist); the
# SQLite library is written to the user's data folder at runtime, never inside
# the binary, so reinstalling cannot lose her memory.
#
# Build (from the repo root):
#   npm run build
#   .venv/bin/pyinstaller --noconfirm --clean desktop/sidecar.spec
#   -> dist/ella-server(.exe)
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
HUD = ROOT / "web" / "dist"

if not (HUD / "index.html").exists():
    raise SystemExit("web/dist is missing - run `npm run build` before freezing")

hidden = [
    "server.app", "server.hub", "server.store", "server.protocol", "server.llm",
    "server.providers", "server.tts", "server.persona", "server.tools",
    "server.agents", "server.connectors", "server.research", "server.models",
    "server.pc", "server.pcintent",
    "uvicorn.logging", "uvicorn.loops", "uvicorn.loops.auto",
    "uvicorn.protocols", "uvicorn.protocols.http", "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl", "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto", "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan", "uvicorn.lifespan.on",
    "h11", "websockets", "anyio", "httpx", "pydantic", "aiosqlite",
]

datas = [(str(HUD), "web/dist")]
# The classic voice panel (index.html + js + css + icons) is the window's home;
# without it the packaged app could only show the HUD.
for _one in ("index.html", "sw.js", "manifest.webmanifest"):
    _p = ROOT / _one
    if _p.exists():
        datas.append((str(_p), "."))
for _sub in ("js", "css", "icons"):
    _dir = ROOT / _sub
    if _dir.exists():
        datas.append((str(_dir), _sub))

a = Analysis(
    [str(ROOT / "scripts" / "ella_server.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "PIL", "cv2", "sounddevice"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ella-server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,          # windows_subsystem: no black console window
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
