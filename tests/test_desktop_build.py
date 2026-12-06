"""The desktop build's own inputs: a bad spec or config only shows up as a
failed installer build, long after the change that caused it.

These are cheap structural checks: the spec parses and carries both front ends,
and the shell and the backend agree on the port and the sidecar name.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "desktop" / "sidecar.spec"
CONF = ROOT / "desktop" / "src-tauri" / "tauri.conf.json"
MAIN = ROOT / "desktop" / "src-tauri" / "src" / "main.rs"


def run_spec() -> dict:
    """Execute the spec against stubs, the way PyInstaller reads it."""
    captured: dict = {}

    class Bundle:
        pure: list = []
        scripts: list = []
        binaries: list = []
        datas: list = []

    def analysis(*args, **kwargs):
        captured.update(kwargs)
        return Bundle()

    def pyz(_a):
        return object()

    def exe(*_a, **_k):
        return object()

    globals_ = {
        "SPECPATH": str(SPEC.parent),
        "Analysis": analysis,
        "PYZ": pyz,
        "EXE": exe,
    }
    exec(compile(SPEC.read_text(), str(SPEC), "exec"), globals_)
    return captured


def test_spec_parses():
    ast.parse(SPEC.read_text())


def test_spec_ships_both_front_ends():
    datas = run_spec()["datas"]
    dests = {dest for _src, dest in datas}
    assert "web/dist" in dests, "the HUD would be missing from the frozen app"
    assert {"js", "css", "icons"} <= dests, "the voice panel would be missing"
    assert "." in dests, "index.html would be missing"


def test_spec_keeps_the_desktop_modules():
    hidden = run_spec()["hiddenimports"]
    assert {"server.app", "server.pc", "server.pcintent", "uvicorn.lifespan.on"} <= set(hidden)


def test_shell_and_backend_share_the_port():
    conf = json.loads(CONF.read_text())
    url = conf["app"]["windows"][0]["url"]
    assert re.search(r"127\.0\.0\.1:(\d+)", url)
    port = re.search(r"127\.0\.0\.1:(\d+)", url).group(1)
    assert f'const HUD_PORT: &str = "{port}";' in MAIN.read_text()


def test_sidecar_name_matches_the_bundle():
    conf = json.loads(CONF.read_text())
    external = conf["bundle"]["externalBin"]
    assert external == ["binaries/ella-server"]
    assert 'dir.join(name)' in MAIN.read_text()
    assert 'if cfg!(windows) { "ella-server.exe" } else { "ella-server" }' in MAIN.read_text()


def test_windows_icon_exists_and_is_listed():
    conf = json.loads(CONF.read_text())
    ico = ROOT / "desktop" / "src-tauri" / "icons" / "icon.ico"
    assert "icons/icon.ico" in conf["bundle"]["icon"]
    assert ico.exists(), "tauri-build refuses the Windows build without icon.ico"
    head = ico.read_bytes()[:4]
    assert head == b"\x00\x00\x01\x00", "not an ICO file"
    assert ico.stat().st_size > 1024


def test_bundle_targets_are_host_valid():
    # A fixed list of dmg/deb/appimage/nsi makes `tauri build` ask for bundles
    # the host cannot make, which fails the whole build; "all" means the ones
    # this platform supports (nsis on Windows, dmg on macOS, deb on Linux).
    conf = json.loads(CONF.read_text())
    assert conf["bundle"]["targets"] == "all"
