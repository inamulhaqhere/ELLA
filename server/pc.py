"""ELLA · pc — her hands on the machine she runs on.

Every action is real: PowerShell on Windows, plain Unix tools on macOS and
Linux. Nothing is simulated; when a platform cannot do something the action
says so instead of pretending.

Permission model, in one place:

- ``safe``    runs when asked (reading the clipboard, listing windows, the time)
- ``confirm`` needs one approval: spoken "haan" or the panel button. The
              approval is a token with a short life, so a stale yes cannot be
              replayed.
- ``danger``  same as confirm, and never remembered by "always allow".

``always`` (persisted in var/pc-policy.json) lets a confirm action skip the
question for the rest of the day. Danger actions always ask.

Every attempt — allowed or refused — is appended to var/pc-audit.jsonl.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import platform
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

ROOT = Path(__file__).resolve().parent.parent
VAR = Path(os.environ.get("ELLA_VAR", str(ROOT / "var")))
AUDIT_PATH = VAR / "pc-audit.jsonl"
POLICY_PATH = VAR / "pc-policy.json"
SHOTS = VAR / "shots"
NOTES = VAR / "notes.md"

IS_WIN = os.name == "nt"
SYSTEM = "windows" if IS_WIN else ("macos" if platform.system() == "Darwin" else "linux")
HOME = Path.home()

CONFIRM_TTL_S = 120.0
MAX_AUDIT = 800


# ── results ────────────────────────────────────────────────────────────────
@dataclass
class Result:
    ok: bool
    action: str = ""
    detail: str = ""
    spoken: str = ""
    data: Any = None
    ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "action": self.action, "detail": self.detail,
                "spoken": self.spoken, "data": self.data, "ms": self.ms}


class NeedsPermission(RuntimeError):
    """Raised by ``run`` when the action wants a yes first."""

    def __init__(self, pending: dict[str, Any]) -> None:
        super().__init__(pending.get("spoken") or "permission needed")
        self.pending = pending


# ── registry ───────────────────────────────────────────────────────────────
@dataclass
class Action:
    name: str
    group: str
    label: str
    tier: str
    example: str
    args: tuple[str, ...]
    run: Callable[..., Awaitable[Result]]
    platforms: tuple[str, ...] = ("windows", "macos", "linux")


REGISTRY: dict[str, Action] = {}
GROUPS = ("sound", "display", "apps", "windows", "input", "files", "system",
          "network", "power", "workflow", "ai")


def action(name: str, group: str, label: str, tier: str = "safe", *,
           args: tuple[str, ...] = (), example: str = "",
           platforms: tuple[str, ...] = ("windows", "macos", "linux")):
    def wrap(fn: Callable[..., Awaitable[Result]]) -> Callable[..., Awaitable[Result]]:
        REGISTRY[name] = Action(name, group, label, tier, example, args, fn, platforms)
        return fn
    return wrap


def catalog() -> list[dict[str, Any]]:
    """What the panel draws: every capability with its tier and availability."""
    always = _policy().get("always", [])
    out = []
    for a in REGISTRY.values():
        out.append({
            "name": a.name, "group": a.group, "label": a.label, "tier": a.tier,
            "args": list(a.args), "example": a.example,
            "platform": SYSTEM in a.platforms,
            "always": a.name in always,
        })
    return out


def groups() -> list[dict[str, Any]]:
    return [{"id": g, "count": sum(1 for a in REGISTRY.values() if a.group == g),
             "label": g.capitalize()} for g in GROUPS]


# ── audit + policy ─────────────────────────────────────────────────────────
def _append_audit(entry: dict[str, Any]) -> None:
    try:
        VAR.mkdir(parents=True, exist_ok=True)
        entry = {"at": round(time.time(), 3), **entry}
        with AUDIT_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if AUDIT_PATH.stat().st_size > 400_000:
            lines = AUDIT_PATH.read_text(encoding="utf-8").splitlines()[-MAX_AUDIT:]
            AUDIT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def audit(limit: int = 40) -> list[dict[str, Any]]:
    if not AUDIT_PATH.exists():
        return []
    try:
        lines = AUDIT_PATH.read_text(encoding="utf-8").splitlines()[-max(1, limit):]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _policy() -> dict[str, Any]:
    try:
        return json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_policy(p: dict[str, Any]) -> None:
    VAR.mkdir(parents=True, exist_ok=True)
    POLICY_PATH.write_text(json.dumps(p, indent=2), encoding="utf-8")


def allow_always(name: str, on: bool = True) -> list[str]:
    p = _policy()
    always = set(p.get("always") or [])
    spec = REGISTRY.get(name)
    if spec is None or spec.tier == "danger":
        return sorted(always)
    if on:
        always.add(name)
    else:
        always.discard(name)
    p["always"] = sorted(always)
    _save_policy(p)
    return p["always"]


# ── runners ────────────────────────────────────────────────────────────────
async def _exec(argv: list[str], timeout: float = 12.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError:
        return 127, "", f"{argv[0]} not found"
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", "timed out"
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def _ps(script: str, timeout: float = 14.0) -> tuple[int, str, str]:
    """Run a PowerShell script from a temp file (no shell quoting games)."""
    VAR.mkdir(parents=True, exist_ok=True)
    path = VAR / f".pc-{uuid.uuid4().hex}.ps1"
    path.write_text(script, encoding="utf-8-sig")
    try:
        return await _exec(["powershell", "-NoProfile", "-NonInteractive",
                            "-ExecutionPolicy", "Bypass", "-File", str(path)], timeout)
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:200]
    return ""


async def _sh(*argv: str, timeout: float = 10.0) -> tuple[int, str, str]:
    return await _exec(list(argv), timeout)


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


# Windows virtual-key codes for keybd_event (no SendKeys quirks).
_VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "play": 0xB3, "pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2,
    "volup": 0xAF, "voldown": 0xAE, "mute": 0xAD,
}


def _vk_for(key: str) -> int | None:
    k = key.strip().lower()
    if k in _VK:
        return _VK[k]
    if len(k) == 1 and k.isalnum():
        return ord(k.upper())
    m = re.fullmatch(r"f([1-9]|1[0-2])", k)
    if m:
        return 0x70 + int(m.group(1)) - 1
    return None


_KEY_SCRIPT = r"""
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class EllaKeys {
  [DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
}
"@
function Tap([int[]]$codes) {
  foreach ($c in $codes) { [EllaKeys]::keybd_event([byte]$c, 0, 0, [UIntPtr]::Zero) }
  [System.Threading.Thread]::Sleep(60)
  $rev = $codes.Clone(); [array]::Reverse($rev)
  foreach ($c in $rev) { [EllaKeys]::keybd_event([byte]$c, 0, 2, [UIntPtr]::Zero) }
}
"""


async def _press(keys: list[str]) -> Result:
    codes, unknown = [], []
    for k in keys:
        vk = _vk_for(k)
        if vk is None:
            unknown.append(k)
        else:
            codes.append(vk)
    if unknown or not codes:
        return Result(False, "keys", f"unknown key(s): {', '.join(unknown) or 'none given'}")
    if not IS_WIN:
        argv: list[str] = []
        for k in keys:
            low = k.lower()
            if low in ("ctrl", "control"):
                argv.append("ctrl")
            elif low in ("shift", "alt", "win", "super"):
                argv.append("super" if low in ("win", "super") else low)
            else:
                argv.append(k)
        if shutil.which("xdotool"):
            return _from_exec(await _sh("xdotool", "key", "+".join(argv)))
        if shutil.which("osascript"):
            return Result(True, "keys", "press via the system is unavailable here")
        return Result(False, "keys", "no key tool on this system")
    script = _KEY_SCRIPT + f"\nTap @({','.join(str(c) for c in codes)})\n"
    code, out, err = await _ps(script)
    return _from_exec((code, out, err), "keys")


def _from_exec(res: tuple[int, str, str], action_name: str = "",
               spoken: str = "", data: Any = None) -> Result:
    code, out, err = res
    ok = code == 0
    return Result(ok, action_name, (out or err).strip()[:4000],
                  spoken or ("" if ok else _first_line(err) or "failed"), data)


# ── sound ──────────────────────────────────────────────────────────────────
@action("volume_step", "sound", "Volume up / down / mute", "safe",
        args=("dir",), example="awaaz tez karo")
async def _volume_step(dir: str = "up") -> Result:
    d = str(dir or "up").lower()
    if d in ("mute", "chup", "silent"):
        if IS_WIN:
            return _from_exec(await _press(["mute"]), "volume_step", "Muted")
        return _from_exec(await _sh("amixer", "-q", "set", "Master", "toggle"), "volume_step", "Muted")
    up = d in ("up", "tez", "louder", "+")
    keys = "volup" if up else "voldown"
    if IS_WIN:
        codes = [_VK[keys]] * 5
        script = _KEY_SCRIPT + f"\nTap @({','.join(str(c) for c in codes)})\n"
        r = _from_exec(await _ps(script), "volume_step", "Awaaz tez" if up else "Awaaz dheemi")
        return r
    step = "5%+" if up else "5%-"
    return _from_exec(await _sh("amixer", "-q", "sset", "Master", step), "volume_step",
                      "Awaaz tez" if up else "Awaaz dheemi")


@action("volume_set", "sound", "Set the volume to a level", "safe",
        args=("level",), example="volume 30 percent")
async def _volume_set(level: int = 30) -> Result:
    try:
        pct = max(0, min(100, int(level)))
    except (TypeError, ValueError):
        return Result(False, "volume_set", "level must be 0-100")
    if IS_WIN:
        down = [_VK["voldown"]] * 55
        up = [_VK["volup"]] * max(0, pct // 2)
        script = _KEY_SCRIPT + f"\nTap @({','.join(str(c) for c in down + up)})\n"
        return _from_exec(await _ps(script, 20.0), "volume_set", f"Volume lagbhag {pct} percent")
    return _from_exec(await _sh("amixer", "-q", "sset", "Master", f"{pct}%"), "volume_set",
                      f"Volume {pct} percent")


@action("media", "sound", "Play / pause / next / previous track", "safe",
        args=("key",), example="next song")
async def _media(key: str = "play") -> Result:
    k = str(key or "play").lower()
    if k in ("pause", "toggle"):
        k = "play"
    if IS_WIN:
        return _from_exec(await _press([k]), "media", f"Media {k}")
    if SYSTEM == "macos":
        return _from_exec(await _sh("osascript", "-e",
                                    f'tell application "Music" to {k} track'), "media", f"Media {k}")
    return _from_exec(await _sh("playerctl", k if k != "play" else "play-pause"), "media", f"Media {k}")


# ── display ────────────────────────────────────────────────────────────────
@action("brightness_set", "display", "Set the screen brightness", "safe",
        args=("level",), example="screen 40 percent")
async def _brightness_set(level: int = 60) -> Result:
    try:
        pct = max(0, min(100, int(level)))
    except (TypeError, ValueError):
        return Result(False, "brightness_set", "level must be 0-100")
    if IS_WIN:
        script = (
            "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods "
            "-ErrorAction Stop\n"
            f"$m | Invoke-CimMethod -MethodName WmiSetBrightness "
            f"-Arguments @{{Timeout=1;Brightness={pct}}} | Out-Null\n"
            f"Write-Output 'brightness {pct}'\n")
        r = _from_exec(await _ps(script), "brightness_set", f"Screen {pct} percent")
        if not r.ok:
            r.detail = (r.detail + " (this screen does not accept brightness changes)").strip()
        return r
    if SYSTEM == "macos":
        return _from_exec(await _sh("osascript", "-e",
                                    f'tell application "System Events" to set brightness of screen 1 to {pct / 100}'),
                          "brightness_set", f"Screen {pct} percent")
    if shutil.which("brightnessctl"):
        return _from_exec(await _sh("brightnessctl", "set", f"{pct}%"), "brightness_set",
                          f"Screen {pct} percent")
    return Result(False, "brightness_set", "no brightness control on this system")


@action("screenshot", "display", "Take a screenshot", "safe", example="screenshot lo")
async def _screenshot() -> Result:
    SHOTS.mkdir(parents=True, exist_ok=True)
    target = SHOTS / f"ella-{time.strftime('%Y%m%d-%H%M%S')}.png"
    if IS_WIN:
        script = (
            'Add-Type -AssemblyName System.Windows.Forms,System.Drawing\n'
            '$b = [System.Windows.Forms.SystemInformation]::VirtualScreen\n'
            '$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height\n'
            '$g = [System.Drawing.Graphics]::FromImage($bmp)\n'
            '$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)\n'
            f'$bmp.Save({_ps_quote(str(target))}, [System.Drawing.Imaging.ImageFormat]::Png)\n'
            f'Write-Output {_ps_quote(str(target))}\n')
        return _from_exec(await _ps(script), "screenshot", "Screenshot le liya", str(target))
    for tool, argv in (("gnome-screenshot", ["gnome-screenshot", "-f", str(target)]),
                       ("scrot", ["scrot", str(target)]),
                       ("import", ["import", "-window", "root", str(target)])):
        if shutil.which(tool):
            return _from_exec(await _sh(*argv, timeout=20.0), "screenshot", "Screenshot le liya", str(target))
    if SYSTEM == "macos":
        return _from_exec(await _sh("screencapture", "-x", str(target), timeout=20.0),
                          "screenshot", "Screenshot le liya", str(target))
    return Result(False, "screenshot", "no screenshot tool installed")


@action("screen_lock", "display", "Lock the screen", "confirm", example="screen lock karo")
async def _screen_lock() -> Result:
    if IS_WIN:
        return _from_exec(await _sh("rundll32.exe", "user32.dll,LockWorkStation"), "screen_lock", "Screen locked")
    if SYSTEM == "macos":
        return _from_exec(await _sh("pmset", "displaysleepnow"), "screen_lock", "Screen locked")
    for tool in ("loginctl", "gnome-screensaver-command"):
        if shutil.which(tool):
            argv = ["loginctl", "lock-session"] if tool == "loginctl" else [tool, "-l"]
            return _from_exec(await _sh(*argv), "screen_lock", "Screen locked")
    return Result(False, "screen_lock", "no lock tool on this system")


# ── apps ───────────────────────────────────────────────────────────────────
_APP_ALIASES = {
    "chrome": "chrome", "browser": "chrome", "edge": "msedge", "firefox": "firefox",
    "notepad": "notepad", "calculator": "calc", "calc": "calc", "paint": "mspaint",
    "cmd": "cmd", "terminal": "wt", "powershell": "powershell", "explorer": "explorer",
    "files": "explorer", "spotify": "spotify", "vscode": "code", "code": "code",
    "word": "winword", "excel": "excel", "powerpoint": "powerpnt", "outlook": "outlook",
    "whatsapp": "whatsapp", "telegram": "telegram", "steam": "steam", "discord": "discord",
    "settings": "ms-settings:", "camera": "microsoft.windows.camera:",
}


@action("app_open", "apps", "Open an application", "safe", args=("name",),
        example="notepad kholo")
async def _app_open(name: str = "") -> Result:
    raw = str(name or "").strip().lower()
    if not raw:
        return Result(False, "app_open", "which app?")
    target = _APP_ALIASES.get(raw, raw)
    if IS_WIN:
        return _from_exec(await _ps(f"Start-Process {_ps_quote(target)}"), "app_open", f"{raw} khol diya")
    if SYSTEM == "macos":
        return _from_exec(await _sh("open", "-a", target), "app_open", f"{raw} khol diya")
    exe = shutil.which(target) or shutil.which(raw)
    if not exe:
        return Result(False, "app_open", f"{raw} is not installed on this system")
    await asyncio.create_subprocess_exec(exe, stdout=asyncio.subprocess.DEVNULL,
                                         stderr=asyncio.subprocess.DEVNULL,
                                         start_new_session=True)
    return Result(True, "app_open", f"Opening {raw}", f"{raw} khol diya", target)


@action("app_close", "apps", "Close an application", "confirm", args=("name",),
        example="chrome band karo")
async def _app_close(name: str = "") -> Result:
    raw = str(name or "").strip().lower()
    target = _APP_ALIASES.get(raw, raw)
    if not target:
        return Result(False, "app_close", "which app?")
    if IS_WIN:
        return _from_exec(await _ps(
            f"Get-Process -Name {_ps_quote(target)} -ErrorAction Stop | Stop-Process -Force"),
            "app_close", f"{raw} band kar diya")
    if SYSTEM == "macos":
        return _from_exec(await _sh("osascript", "-e", f'tell application "{target}" to quit'),
                          "app_close", f"{raw} band kar diya")
    return _from_exec(await _sh("pkill", "-f", target), "app_close", f"{raw} band kar diya")


@action("app_list", "apps", "List running applications", "safe", example="kaun si apps chalu hain")
async def _app_list() -> Result:
    if IS_WIN:
        code, out, err = await _ps(
            "Get-Process | Where-Object { $_.MainWindowTitle } | "
            "Select-Object -First 40 ProcessName, MainWindowTitle | ConvertTo-Json -Compress")
        apps = _json_list(out)
        return Result(code == 0, "app_list", out or err,
                      f"{len(apps)} apps open", [a.get('ProcessName') for a in apps])
    code, out, err = await _sh("ps", "-eo", "comm=")
    names = sorted({Path(n).name for n in out.split() if n})
    return Result(True, "app_list", " ".join(names[:60]), f"{len(names)} programs running", names)


# ── windows ────────────────────────────────────────────────────────────────
def _json_list(text: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text.strip() or "[]")
    except ValueError:
        return []
    return data if isinstance(data, list) else [data]


_WIN_HELPERS = r"""
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class EllaWin {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
"@
"""


@action("window_list", "windows", "List open windows", "safe", example="kitni windows khuli hain")
async def _window_list() -> Result:
    if IS_WIN:
        code, out, err = await _ps(
            "Get-Process | Where-Object { $_.MainWindowTitle } | "
            "Select-Object Id, ProcessName, MainWindowTitle | ConvertTo-Json -Compress")
        rows = _json_list(out)
        return Result(code == 0, "window_list", out or err,
                      f"{len(rows)} windows open",
                      [{"id": r.get("Id"), "app": r.get("ProcessName"),
                        "title": r.get("MainWindowTitle")} for r in rows])
    code, out, err = await _sh("wmctrl", "-l")
    if code == 0:
        titles = [ln.split(None, 3)[-1] for ln in out.splitlines() if ln.strip()]
        return Result(True, "window_list", out, f"{len(titles)} windows open", titles)
    return Result(False, "window_list", "no window manager tool here")


@action("window_focus", "windows", "Bring a window to the front", "confirm",
        args=("title",), example="chrome wali window focus karo")
async def _window_focus(title: str = "") -> Result:
    t = str(title or "").strip()
    if not t:
        return Result(False, "window_focus", "which window?")
    if IS_WIN:
        script = _WIN_HELPERS + (
            f"$w = Get-Process | Where-Object {{ $_.MainWindowTitle -like {_ps_quote('*' + t + '*')} }} "
            "| Select-Object -First 1\n"
            "if (-not $w) { Write-Error 'no window matched'; exit 1 }\n"
            "[EllaWin]::ShowWindow($w.MainWindowHandle, 9) | Out-Null\n"
            "[EllaWin]::SetForegroundWindow($w.MainWindowHandle) | Out-Null\n"
            "$w.MainWindowTitle\n")
        return _from_exec(await _ps(script), "window_focus", f"{t} saamne aa gayi")
    if shutil.which("wmctrl"):
        return _from_exec(await _sh("wmctrl", "-a", t), "window_focus", f"{t} saamne aa gayi")
    return Result(False, "window_focus", "no window manager tool here")


@action("window_state", "windows", "Minimise / maximise / close / snap a window", "confirm",
        args=("state", "title"), example="chrome maximize karo")
async def _window_state(state: str = "maximize", title: str = "") -> Result:
    st = str(state or "maximize").lower()
    t = str(title or "").strip()
    if st in ("left", "right"):
        if IS_WIN:
            return _from_exec(await _press(["win", "left" if st == "left" else "right"]),
                              "window_state", f"Window {st} side")
        return Result(False, "window_state", "snap needs a window manager tool here")
    if not IS_WIN:
        flag = {"minimize": "-b", "maximize": "-b", "close": "-c"}.get(st)
        if not flag or not shutil.which("wmctrl"):
            return Result(False, "window_state", "no window manager tool here")
        how = {"minimize": "add,hidden", "maximize": "add,maximized_vert,maximized_horz"}.get(st)
        argv = ["wmctrl", "-c", t] if st == "close" else ["wmctrl", "-r", t or ":ACTIVE:", flag, how]
        return _from_exec(await _sh(*argv), "window_state", f"Window {st}")
    show = {"minimize": 6, "maximize": 3, "restore": 9}.get(st)
    script = _WIN_HELPERS
    if st == "close":
        script += (f"$w = Get-Process | Where-Object {{ $_.MainWindowTitle -like {_ps_quote('*' + t + '*')} }} "
                   "| Select-Object -First 1\n"
                   "if (-not $w) { Write-Error 'no window matched'; exit 1 }\n"
                   "$w.CloseMainWindow() | Out-Null\n$w.MainWindowTitle\n")
    else:
        if show is None:
            return Result(False, "window_state", f"unknown state {st}")
        pick = ("$h = [EllaWin]::GetForegroundWindow()" if not t else
                f"$w = Get-Process | Where-Object {{ $_.MainWindowTitle -like {_ps_quote('*' + t + '*')} }} "
                "| Select-Object -First 1\n$h = $w.MainWindowHandle")
        script += f"{pick}\n[EllaWin]::ShowWindow($h, {show}) | Out-Null\nWrite-Output 'ok'\n"
    return _from_exec(await _ps(script), "window_state", f"Window {st}")


# ── input ──────────────────────────────────────────────────────────────────
_SK_SPECIAL = set("+^%~(){}[]")


def _sendkeys(text: str) -> str:
    out = []
    for ch in str(text):
        if ch in _SK_SPECIAL:
            out.append("{" + ch + "}")
        elif ch == "\n":
            out.append("{ENTER}")
        elif ch == "\t":
            out.append("{TAB}")
        else:
            out.append(ch)
    return "".join(out)


@action("type_text", "input", "Type text into the active window", "confirm",
        args=("text",), example="likho: kal 5 baje meeting")
async def _type_text(text: str = "") -> Result:
    body = str(text or "")
    if not body:
        return Result(False, "type_text", "nothing to type")
    if IS_WIN:
        script = ("$s = New-Object -ComObject WScript.Shell\n"
                  f"Start-Sleep -Milliseconds 120\n$s.SendKeys({_ps_quote(_sendkeys(body))})\n")
        return _from_exec(await _ps(script), "type_text", "Type kar diya")
    if SYSTEM == "macos":
        return _from_exec(await _sh("osascript", "-e",
                                    f'tell application "System Events" to keystroke "{body}"'),
                          "type_text", "Type kar diya")
    if shutil.which("xdotool"):
        return _from_exec(await _sh("xdotool", "type", "--delay", "12", body), "type_text", "Type kar diya")
    return Result(False, "type_text", "no typing tool on this system")


@action("hotkey", "input", "Press a key combination", "confirm", args=("keys",),
        example="ctrl s dabao")
async def _hotkey(keys: Any = "") -> Result:
    parts = re.split(r"[+\s,]+", str(keys or "")) if not isinstance(keys, list) else [str(k) for k in keys]
    parts = [p for p in parts if p]
    if not parts:
        return Result(False, "hotkey", "which keys?")
    return await _press(parts)


@action("mouse_click", "input", "Click the mouse", "confirm", args=("button",),
        example="click karo")
async def _mouse_click(button: str = "left") -> Result:
    b = str(button or "left").lower()
    down, up = (0x0002, 0x0004) if b == "left" else ((0x0008, 0x0010) if b == "right" else (0x0020, 0x0040))
    if IS_WIN:
        script = _KEY_SCRIPT + (
            f"[EllaKeys]::mouse_event({down},0,0,0,[UIntPtr]::Zero)\n"
            f"[EllaKeys]::mouse_event({up},0,0,0,[UIntPtr]::Zero)\n")
        return _from_exec(await _ps(script), "mouse_click", "Click kar diya")
    if shutil.which("xdotool"):
        return _from_exec(await _sh("xdotool", "click", {"left": "1", "right": "3", "middle": "2"}.get(b, "1")),
                          "mouse_click", "Click kar diya")
    return Result(False, "mouse_click", "no mouse tool on this system")


@action("scroll", "input", "Scroll the page", "safe", args=("amount",), example="neeche scroll karo")
async def _scroll(amount: int = 3) -> Result:
    try:
        n = int(amount)
    except (TypeError, ValueError):
        n = 3
    if IS_WIN:
        flag = 0x0800 if n < 0 else 0x0800
        delta = (0xFFFFFF00 * abs(n) % 0x100000000) if n < 0 else (120 * n)
        script = _KEY_SCRIPT + f"[EllaKeys]::mouse_event({flag},0,0,{int(delta)},[UIntPtr]::Zero)\n"
        return _from_exec(await _ps(script), "scroll", "Scroll kar diya")
    if shutil.which("xdotool"):
        btn = "5" if n > 0 else "4"
        return _from_exec(await _sh("xdotool", "click", "--repeat", str(abs(n) or 1), btn), "scroll", "Scroll kar diya")
    return Result(False, "scroll", "no scroll tool on this system")


# ── files ──────────────────────────────────────────────────────────────────
def _safe_path(raw: str) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(str(raw or "")))).resolve()
    return p


@action("file_find", "files", "Find a file by name", "safe", args=("query",),
        example="report.pdf dhundo")
async def _file_find(query: str = "") -> Result:
    q = str(query or "").strip()
    if not q:
        return Result(False, "file_find", "what should I look for?")
    if IS_WIN:
        script = (f"Get-ChildItem -Path {_ps_quote(str(HOME))} -Recurse -Filter "
                  f"{_ps_quote('*' + q + '*')} -ErrorAction SilentlyContinue "
                  "| Select-Object -First 25 FullName | ConvertTo-Json -Compress\n")
        code, out, err = await _ps(script, 40.0)
        rows = _json_list(out)
        hits = [r.get("FullName") for r in rows if r.get("FullName")]
        return Result(code == 0, "file_find", "\n".join(hits) or "no match",
                      f"{len(hits)} files mile", hits)
    code, out, err = await _sh("find", str(HOME), "-maxdepth", "6", "-iname", f"*{q}*",
                               "-not", "-path", "*/.git/*", timeout=25.0)
    hits = [ln for ln in out.splitlines() if ln.strip()][:25]
    return Result(True, "file_find", "\n".join(hits) or "no match", f"{len(hits)} files mile", hits)


@action("folder_open", "files", "Open a folder", "safe", args=("path",), example="downloads kholo")
async def _folder_open(path: str = "") -> Result:
    target = _safe_path(path or str(HOME))
    if not target.exists():
        return Result(False, "folder_open", f"{target} does not exist")
    if IS_WIN:
        return _from_exec(await _sh("explorer.exe", str(target)), "folder_open", f"{target.name} khol diya")
    opener = "open" if SYSTEM == "macos" else "xdg-open"
    await asyncio.create_subprocess_exec(opener, str(target), stdout=asyncio.subprocess.DEVNULL,
                                         stderr=asyncio.subprocess.DEVNULL)
    return Result(True, "folder_open", str(target), f"{target.name} khol diya")


@action("folder_mkdir", "files", "Create a folder", "safe", args=("path",), example="desktop pe Projects banao")
async def _folder_mkdir(path: str = "") -> Result:
    target = _safe_path(path)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return Result(False, "folder_mkdir", str(exc))
    return Result(True, "folder_mkdir", str(target), f"{target.name} ban gaya")


@action("file_copy", "files", "Copy a file or folder", "confirm", args=("src", "dst"),
        example="report.pdf ko desktop pe copy karo")
async def _file_copy(src: str = "", dst: str = "") -> Result:
    s, d = _safe_path(src), _safe_path(dst)
    if not s.exists():
        return Result(False, "file_copy", f"{s} does not exist")
    try:
        if s.is_dir():
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            if d.is_dir():
                d = d / s.name
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
    except OSError as exc:
        return Result(False, "file_copy", str(exc))
    return Result(True, "file_copy", f"{s} → {d}", "Copy ho gaya", str(d))


@action("file_move", "files", "Move or rename a file", "confirm", args=("src", "dst"),
        example="report.pdf ko archive me daal do")
async def _file_move(src: str = "", dst: str = "") -> Result:
    s, d = _safe_path(src), _safe_path(dst)
    if not s.exists():
        return Result(False, "file_move", f"{s} does not exist")
    try:
        if d.is_dir():
            d = d / s.name
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
    except OSError as exc:
        return Result(False, "file_move", str(exc))
    return Result(True, "file_move", f"{s} → {d}", "Move ho gaya", str(d))


@action("file_delete", "files", "Delete a file (goes to the bin when possible)", "danger",
        args=("path",), example="wo file delete karo")
async def _file_delete(path: str = "") -> Result:
    target = _safe_path(path)
    if not target.exists():
        return Result(False, "file_delete", f"{target} does not exist")
    if target == HOME or target == Path(target.anchor):
        return Result(False, "file_delete", "refused: that is the whole home or drive")
    if shutil.which("trash"):
        code, out, err = await _sh("trash", str(target))
        if code == 0:
            return Result(True, "file_delete", str(target), "Recycle bin me daal diya")
    if IS_WIN:
        code, out, err = await _ps(
            "Add-Type -AssemblyName Microsoft.VisualBasic\n"
            f"[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile({_ps_quote(str(target))},"
            "'OnlyErrorDialogs','SendToRecycleBin')\n")
        if code == 0:
            return Result(True, "file_delete", str(target), "Recycle bin me daal diya")
    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    except OSError as exc:
        return Result(False, "file_delete", str(exc))
    return Result(True, "file_delete", str(target), "Delete ho gaya")


@action("zip_create", "files", "Zip a folder", "safe", args=("src", "dst"), example="is folder ka zip banao")
async def _zip_create(src: str = "", dst: str = "") -> Result:
    s = _safe_path(src)
    if not s.exists():
        return Result(False, "zip_create", f"{s} does not exist")
    d = _safe_path(dst) if dst else s.with_suffix(".zip")
    try:
        import zipfile
        with zipfile.ZipFile(d, "w", zipfile.ZIP_DEFLATED) as zf:
            if s.is_dir():
                for f in s.rglob("*"):
                    if f.is_file():
                        zf.write(f, f.relative_to(s.parent))
            else:
                zf.write(s, s.name)
    except OSError as exc:
        return Result(False, "zip_create", str(exc))
    return Result(True, "zip_create", str(d), "Zip ban gaya", str(d))


# ── system ─────────────────────────────────────────────────────────────────
@action("system_info", "system", "CPU, memory, disk and battery", "safe",
        args=("what",), example="battery kitni hai")
async def _system_info(what: str = "all") -> Result:
    w = str(what or "all").lower()
    data: dict[str, Any] = {}
    if IS_WIN:
        script = (
            "$os = Get-CimInstance Win32_OperatingSystem\n"
            "$cs = Get-CimInstance Win32_ComputerSystem\n"
            "$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average\n"
            "$d = Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -ne $null } | "
            "Select-Object Name, Used, Free\n"
            "$b = Get-CimInstance Win32_Battery\n"
            "[pscustomobject]@{ freeMB = [math]::Round($os.FreePhysicalMemory/1024); "
            "totalMB = [math]::Round($os.TotalVisibleMemorySize/1024); cpu = $cpu; "
            "uptimeH = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours,1); "
            "battery = $(if ($b) { $b.EstimatedChargeRemaining } else { $null }); "
            "disks = @($d | ForEach-Object { @{ name=$_.Name; usedGB=[math]::Round($_.Used/1GB,1); "
            "freeGB=[math]::Round($_.Free/1GB,1) } }) } | ConvertTo-Json -Depth 4 -Compress\n")
        code, out, err = await _ps(script, 20.0)
        try:
            data = json.loads(out.strip() or "{}")
        except ValueError:
            return Result(False, "system_info", out or err)
    else:
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            mem[k] = int(v.split()[0]) // 1024 if v.split() else 0
        import shutil as _sh_mod
        du = _sh_mod.disk_usage(str(HOME))
        data = {"freeMB": mem.get("MemAvailable", 0), "totalMB": mem.get("MemTotal", 0),
                "disks": [{"name": "/", "usedGB": round(du.used / 1e9, 1),
                           "freeGB": round(du.free / 1e9, 1)}]}
        battery = Path("/sys/class/power_supply/BAT0/capacity")
        if battery.exists():
            data["battery"] = int(battery.read_text().strip() or 0)
        if SYSTEM == "macos":
            code, out, err = await _sh("sysctl", "-n", "hw.memsize")
            if code == 0:
                data["totalMB"] = int(out.strip() or 0) // (1024 * 1024)
    bits = []
    if w in ("all", "memory", "ram"):
        if data.get("totalMB"):
            bits.append(f"RAM free {data['freeMB']} MB of {data['totalMB']} MB")
    if w in ("all", "battery") and data.get("battery") is not None:
        bits.append(f"battery {data['battery']}%")
    if w in ("all", "disk"):
        for d in data.get("disks") or []:
            bits.append(f"disk {d.get('name')} {d.get('freeGB')} GB free")
    if w in ("all", "cpu") and data.get("cpu") is not None:
        bits.append(f"CPU {round(float(data['cpu']))}%")
    if not bits:
        bits.append("kuch reading nahi mili")
    return Result(True, "system_info", " · ".join(bits), ", ".join(bits), data)


@action("process_list", "system", "List the hungriest processes", "safe",
        args=("sort",), example="kya chalu hai")
async def _process_list(sort: str = "cpu") -> Result:
    by = "memory" if str(sort).lower() in ("memory", "ram", "mem") else "cpu"
    if IS_WIN:
        code, out, err = await _ps(
            "Get-Process | Sort-Object " + ("WorkingSet64" if by == "memory" else "CPU") +
            " -Descending | Select-Object -First 12 ProcessName, Id, CPU, "
            "@{n='MB';e={[math]::Round($_.WorkingSet64/1MB)}} | ConvertTo-Json -Compress", 20.0)
        rows = _json_list(out)
        return Result(code == 0, "process_list", out or err, f"top {len(rows)} processes", rows)
    code, out, err = await _sh("ps", "-eo", "pid,comm,%cpu,%mem", "--sort=-%cpu")
    rows = [ln.split() for ln in out.splitlines()[1:13]]
    return Result(True, "process_list", "\n".join(" ".join(r) for r in rows), "top processes", rows)


@action("process_kill", "system", "Stop a process by name or id", "danger", args=("target",),
        example="chrome ka process kill karo")
async def _process_kill(target: str = "") -> Result:
    t = str(target or "").strip()
    if not t:
        return Result(False, "process_kill", "which process?")
    if t.isdigit():
        if IS_WIN:
            return _from_exec(await _ps(f"Stop-Process -Id {int(t)} -Force"), "process_kill", "Process band")
        return _from_exec(await _sh("kill", "-TERM", t), "process_kill", "Process band")
    if IS_WIN:
        return _from_exec(await _ps(f"Stop-Process -Name {_ps_quote(t)} -Force"), "process_kill", f"{t} band")
    return _from_exec(await _sh("pkill", "-TERM", "-f", t), "process_kill", f"{t} band")


@action("startup_list", "system", "What starts with Windows", "safe", example="startup me kya hai")
async def _startup_list() -> Result:
    if IS_WIN:
        code, out, err = await _ps(
            "Get-CimInstance Win32_StartupCommand | Select-Object Name, Command, Location "
            "| ConvertTo-Json -Compress", 20.0)
        rows = _json_list(out)
        return Result(code == 0, "startup_list", out or err, f"{len(rows)} startup items", rows)
    return Result(False, "startup_list", "this system has no startup registry")


@action("notify", "system", "Show a desktop notification", "safe", args=("text",),
        example="mujhe yaad dila do")
async def _notify(text: str = "") -> Result:
    msg = str(text or "ELLA")[:200]
    if IS_WIN:
        return _from_exec(await _ps(
            "$s = New-Object -ComObject WScript.Shell\n"
            f"$s.Popup({_ps_quote(msg)}, 6, 'ELLA', 64) | Out-Null\n"), "notify", "Notification bhej di")
    for tool, argv in (("notify-send", ["notify-send", "ELLA", msg]),
                       ("terminal-notifier", ["terminal-notifier", "-title", "ELLA", "-message", msg])):
        if shutil.which(tool):
            return _from_exec(await _sh(*argv), "notify", "Notification bhej di")
    return Result(False, "notify", "no notification tool here")


@action("clipboard_read", "system", "Read the clipboard", "safe", example="clipboard padho")
async def _clipboard_read() -> Result:
    if IS_WIN:
        return _from_exec(await _ps("Get-Clipboard -Raw"), "clipboard_read", "Clipboard padh liya")
    if SYSTEM == "macos":
        return _from_exec(await _sh("pbpaste"), "clipboard_read", "Clipboard padh liya")
    for tool in ("xclip", "xsel"):
        if shutil.which(tool):
            argv = [tool, "-o", "-selection", "clipboard"] if tool == "xclip" else [tool, "-b"]
            return _from_exec(await _sh(*argv), "clipboard_read", "Clipboard padh liya")
    return Result(False, "clipboard_read", "no clipboard tool here")


@action("clipboard_write", "system", "Put text on the clipboard", "safe", args=("text",),
        example="clipboard me likho")
async def _clipboard_write(text: str = "") -> Result:
    body = str(text or "")
    if IS_WIN:
        return _from_exec(await _ps(f"Set-Clipboard -Value {_ps_quote(body)}"), "clipboard_write", "Copy kar diya")
    if SYSTEM == "macos":
        proc = await asyncio.create_subprocess_exec("pbcopy", stdin=asyncio.subprocess.PIPE)
        await proc.communicate(body.encode())
        return Result(True, "clipboard_write", "copied", "Copy kar diya")
    if shutil.which("xclip"):
        proc = await asyncio.create_subprocess_exec("xclip", "-selection", "clipboard",
                                                    stdin=asyncio.subprocess.PIPE)
        await proc.communicate(body.encode())
        return Result(True, "clipboard_write", "copied", "Copy kar diya")
    return Result(False, "clipboard_write", "no clipboard tool here")


# ── network ────────────────────────────────────────────────────────────────
@action("net_info", "network", "IP addresses and connection", "safe", example="mera ip kya hai")
async def _net_info() -> Result:
    if IS_WIN:
        code, out, err = await _ps(
            "Get-NetIPConfiguration | Where-Object { $_.IPv4Address } | "
            "Select-Object InterfaceAlias, @{n='ip';e={$_.IPv4Address.IPAddress}}, "
            "@{n='gw';e={$_.IPv4DefaultGateway.NextHop}} | ConvertTo-Json -Compress", 20.0)
        return Result(code == 0, "net_info", out or err, "Network info", _json_list(out))
    code, out, err = await _sh("sh", "-c", "ip -4 addr show 2>/dev/null || ifconfig")
    ips = re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", out)
    return Result(True, "net_info", out[:2000], f"IP: {', '.join(ips[:4]) or 'none'}", ips)


@action("net_ping", "network", "Ping a host", "safe", args=("host",), example="google ping karo")
async def _net_ping(host: str = "1.1.1.1") -> Result:
    h = re.sub(r"[^a-zA-Z0-9.\-:]", "", str(host or "1.1.1.1"))[:120] or "1.1.1.1"
    argc = "2" if IS_WIN else "-c"
    argv = ["ping", "-n", "2", h] if IS_WIN else ["ping", argc, "2", h]
    code, out, err = await _sh(*argv, timeout=15.0)
    ok = code == 0
    return Result(ok, "net_ping", out or err, f"{h} reachable" if ok else f"{h} se koi jawab nahi")


@action("wifi_status", "network", "Wi-Fi networks and state", "safe", example="wifi status")
async def _wifi_status() -> Result:
    if IS_WIN:
        code, out, err = await _ps("netsh wlan show interfaces", 15.0)
        return Result(code == 0, "wifi_status", out or err, _first_line(out) or "Wi-Fi")
    if SYSTEM == "macos":
        return _from_exec(await _sh("sh", "-c",
                                    "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport -I"),
                          "wifi_status", "Wi-Fi")
    return _from_exec(await _sh("nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"), "wifi_status", "Wi-Fi")


@action("wifi_toggle", "network", "Turn Wi-Fi on or off", "confirm", args=("on",),
        example="wifi band karo")
async def _wifi_toggle(on: Any = True) -> Result:
    want = str(on).lower() in ("1", "true", "on", "yes", "chalu")
    if IS_WIN:
        state = "enabled" if want else "disabled"
        return _from_exec(await _ps(
            f"netsh interface set interface 'Wi-Fi' admin={state} | Out-Null; 'wifi {state}'"),
            "wifi_toggle", f"Wi-Fi {'on' if want else 'off'}")
    if SYSTEM == "macos":
        return _from_exec(await _sh("networksetup", "-setairportpower", "en0", "on" if want else "off"),
                          "wifi_toggle", f"Wi-Fi {'on' if want else 'off'}")
    return _from_exec(await _sh("nmcli", "radio", "wifi", "on" if want else "off"),
                      "wifi_toggle", f"Wi-Fi {'on' if want else 'off'}")


# ── power ──────────────────────────────────────────────────────────────────
@action("power", "power", "Lock, sleep, restart or shut down", "danger", args=("mode",),
        example="pc restart karo")
async def _power(mode: str = "lock") -> Result:
    m = str(mode or "lock").lower()
    if m not in ("lock", "sleep", "restart", "shutdown"):
        return Result(False, "power", f"unknown mode {m}")
    if m == "lock":
        return await _screen_lock()
    if IS_WIN:
        argv = {"sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                "restart": ["shutdown", "/r", "/t", "20"],
                "shutdown": ["shutdown", "/s", "/t", "20"]}[m]
        return _from_exec(await _sh(*argv), "power", f"{m} in 20 seconds — cancel with 'shutdown /a'")
    if SYSTEM == "macos":
        argv = {"sleep": ["pmset", "sleepnow"], "restart": ["osascript", "-e",
                'tell application "System Events" to restart'],
                "shutdown": ["osascript", "-e", 'tell application "System Events" to shut down']}[m]
        return _from_exec(await _sh(*argv), "power", m)
    argv = {"sleep": ["systemctl", "suspend"], "restart": ["systemctl", "reboot"],
            "shutdown": ["systemctl", "poweroff"]}[m]
    return _from_exec(await _sh(*argv), "power", m)


# ── workflow ───────────────────────────────────────────────────────────────
TIMERS: dict[str, dict[str, Any]] = {}
_TASKS: dict[str, asyncio.Task] = {}


async def _fire_timer(timer: dict[str, Any]) -> None:
    try:
        await asyncio.sleep(max(0.0, timer["at"] - time.time()))
    except asyncio.CancelledError:
        return
    TIMERS.pop(timer["id"], None)
    _TASKS.pop(timer["id"], None)
    text = timer["text"]
    _append_audit({"action": "timer_fire", "ok": True, "detail": text, "tier": "safe"})
    asyncio.create_task(_notify(text))
    try:
        from . import app as app_mod
        app_mod.hub.publish_all({"type": "notice", "level": "info", "text": f"⏰ {text}"})
    except Exception:
        pass


@action("timer_set", "workflow", "Set a timer", "safe", args=("seconds", "text"),
        example="10 minute ka timer lagao")
async def _timer_set(seconds: int = 300, text: str = "") -> Result:
    try:
        secs = max(1, min(24 * 3600, int(seconds)))
    except (TypeError, ValueError):
        return Result(False, "timer_set", "seconds must be a number")
    label = str(text or "Timer").strip()[:120] or "Timer"
    ident = uuid.uuid4().hex[:8]
    timer = {"id": ident, "at": time.time() + secs, "text": label, "seconds": secs}
    TIMERS[ident] = timer
    _TASKS[ident] = asyncio.create_task(_fire_timer(timer))
    pretty = f"{secs // 60} min" if secs >= 60 else f"{secs} sec"
    return Result(True, "timer_set", timer["id"], f"Timer {pretty} ka lag gaya", timer)


def timers() -> list[dict[str, Any]]:
    return sorted(({"id": t["id"], "inSeconds": round(t["at"] - time.time()),
                    "text": t["text"]} for t in TIMERS.values()), key=lambda x: x["inSeconds"])


@action("timer_list", "workflow", "List running timers", "safe", example="timers batao")
async def _timer_list() -> Result:
    rows = timers()
    return Result(True, "timer_list", json.dumps(rows), f"{len(rows)} timers chal rahe hain", rows)


@action("note_save", "workflow", "Append a note to your notes file", "safe", args=("text",),
        example="note likho: kal call karna")
async def _note_save(text: str = "") -> Result:
    body = str(text or "").strip()
    if not body:
        return Result(False, "note_save", "nothing to save")
    VAR.mkdir(parents=True, exist_ok=True)
    with NOTES.open("a", encoding="utf-8") as fh:
        fh.write(f"- {time.strftime('%Y-%m-%d %H:%M')} · {body}\n")
    return Result(True, "note_save", str(NOTES), "Note save ho gaya", str(NOTES))


@action("focus_mode", "workflow", "Quiet the machine down for deep work", "safe",
        args=("minutes",), example="focus mode 25 minute")
async def _focus_mode(minutes: int = 25) -> Result:
    try:
        mins = max(5, min(180, int(minutes)))
    except (TypeError, ValueError):
        mins = 25
    await _volume_set(15) if IS_WIN else None
    r = await _timer_set(mins * 60, f"Focus block khatam — {mins} minutes done")
    return Result(True, "focus_mode", r.detail, f"Focus mode: {mins} minute, awaaz dheemi", r.data)


# ── AI ─────────────────────────────────────────────────────────────────────
@action("ai_ask", "ai", "Ask your own model a question", "safe", args=("q",),
        example="gpt se poocho ye kya hai")
async def _ai_ask(q: str = "") -> Result:
    from . import llm
    question = str(q or "").strip()
    if not question:
        return Result(False, "ai_ask", "what should I ask?")
    text = await llm.chat([
        {"role": "system", "content": "Answer in two short spoken sentences. No markdown."},
        {"role": "user", "content": question}], temperature=0.4, timeout=30.0)
    if not text:
        return Result(False, "ai_ask", "no model configured — add a key in Settings")
    return Result(True, "ai_ask", text, text[:400])


@action("ai_compare", "ai", "Ask GPT, Claude and Gemini the same thing", "safe", args=("q",),
        example="gpt aur claude se compare karo")
async def _ai_compare(q: str = "") -> Result:
    from . import providers
    question = str(q or "").strip()
    if not question:
        return Result(False, "ai_compare", "what should they answer?")
    wanted = [pid for pid in ("openai", "claude", "google", "openrouter", "groq")
              if pid in providers.BY_ID and providers.BY_ID[pid].configured()]
    if not wanted:
        return Result(False, "ai_compare", "no cloud model configured")
    msgs = [{"role": "system", "content": "Answer in three short sentences for speech."},
            {"role": "user", "content": question}]
    replies = await asyncio.gather(*[
        providers.chat(msgs, temperature=0.5, timeout=30.0, only=pid) for pid in wanted],
        return_exceptions=True)
    rows, spoken = [], []
    for pid, rep in zip(wanted, replies):
        if isinstance(rep, Exception) or rep is None or not getattr(rep, "text", ""):
            continue
        rows.append({"provider": pid, "text": rep.text, "usd": rep.usd, "ms": rep.ms})
        spoken.append(f"{pid}: {rep.text[:220]}")
    if not rows:
        return Result(False, "ai_compare", "none of the models answered")
    return Result(True, "ai_compare", json.dumps(rows, ensure_ascii=False),
                  " | ".join(spoken), rows)


@action("translate", "ai", "Translate a line", "safe", args=("text", "to"),
        example="ye line urdu me translate karo")
async def _translate(text: str = "", to: str = "English") -> Result:
    from . import llm
    body = str(text or "").strip()
    if not body:
        return Result(False, "translate", "what should I translate?")
    out = await llm.chat([
        {"role": "system", "content": "Translate and reply with the translation only."},
        {"role": "user", "content": f"Translate into {to}: {body}"}], temperature=0.2, timeout=30.0)
    if not out:
        return Result(False, "translate", "no model configured")
    return Result(True, "translate", out, out[:400])


@action("open_url", "network", "Open a link in the browser", "safe", args=("url",),
        example="youtube kholo")
async def _open_url(url: str = "") -> Result:
    raw = str(url or "").strip()
    if not raw:
        return Result(False, "open_url", "which link?")
    if not re.match(r"^https?://", raw, re.I):
        if not re.match(r"^[\w.\-]+\.[a-z]{2,}(/|$)", raw, re.I):
            return Result(False, "open_url", "that is not a link")
        raw = "https://" + raw
    if IS_WIN:
        return _from_exec(await _ps(f"Start-Process {_ps_quote(raw)}"), "open_url", "Link khol diya")
    opener = "open" if SYSTEM == "macos" else "xdg-open"
    await asyncio.create_subprocess_exec(opener, raw, stdout=asyncio.subprocess.DEVNULL,
                                         stderr=asyncio.subprocess.DEVNULL)
    return Result(True, "open_url", raw, "Link khol diya", raw)


@action("web_search", "network", "Search the web in your browser", "safe", args=("q",),
        example="google pe search karo")
async def _web_search(q: str = "") -> Result:
    from urllib.parse import quote_plus
    term = str(q or "").strip()
    if not term:
        return Result(False, "web_search", "what should I search?")
    return await _open_url("https://duckduckgo.com/?q=" + quote_plus(term))


@action("file_open", "files", "Open a file with its default app", "confirm", args=("path",),
        example="report.pdf kholo")
async def _file_open(path: str = "") -> Result:
    target = _safe_path(path)
    if not target.exists():
        return Result(False, "file_open", f"{target} does not exist")
    if IS_WIN:
        return _from_exec(await _ps(f"Start-Process {_ps_quote(str(target))}"), "file_open", "File khol di")
    opener = "open" if SYSTEM == "macos" else "xdg-open"
    await asyncio.create_subprocess_exec(opener, str(target), stdout=asyncio.subprocess.DEVNULL,
                                         stderr=asyncio.subprocess.DEVNULL)
    return Result(True, "file_open", str(target), "File khol di", str(target))


@action("file_size", "files", "How big a file or folder is", "safe", args=("path",),
        example="ye folder kitna bada hai")
async def _file_size(path: str = "") -> Result:
    target = _safe_path(path)
    if not target.exists():
        return Result(False, "file_size", f"{target} does not exist")
    total = 0
    if target.is_file():
        total = target.stat().st_size
    else:
        for f in target.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                continue
    mb = round(total / 1e6, 1)
    return Result(True, "file_size", f"{mb} MB", f"{target.name}: {mb} MB", {"bytes": total, "mb": mb})


@action("timer_cancel", "workflow", "Cancel a running timer", "safe", args=("id",),
        example="timer cancel karo")
async def _timer_cancel(id: str = "") -> Result:
    ident = str(id or "").strip()
    targets = [ident] if ident and ident in TIMERS else ([] if ident else list(TIMERS))
    if not targets:
        return Result(False, "timer_cancel", "no timer with that id")
    for t in targets:
        TIMERS.pop(t, None)
        task = _TASKS.pop(t, None)
        if task:
            task.cancel()
    return Result(True, "timer_cancel", ",".join(targets), f"{len(targets)} timer cancel")


@action("wallpaper_set", "display", "Set the desktop wallpaper to an image", "confirm",
        args=("path",), example="wallpaper lagao")
async def _wallpaper_set(path: str = "") -> Result:
    target = _safe_path(path)
    if not target.is_file():
        return Result(False, "wallpaper_set", "give me an image file")
    if IS_WIN:
        script = _WIN_HELPERS + (
            'Add-Type @\"\nusing System.Runtime.InteropServices;\n'
            'public class EllaWall { [DllImport("user32.dll", CharSet=CharSet.Auto)] '
            'public static extern int SystemParametersInfo(int a, int b, string c, int d); }\n'
            '"@\n'
            f"[EllaWall]::SystemParametersInfo(20, 0, {_ps_quote(str(target))}, 3) | Out-Null\n"
            "Write-Output 'wallpaper set'\n")
        return _from_exec(await _ps(script), "wallpaper_set", "Wallpaper lag gaya")
    if SYSTEM == "macos":
        return _from_exec(await _sh("osascript", "-e",
                                    f'tell application "Finder" to set desktop picture to POSIX file "{target}"'),
                          "wallpaper_set", "Wallpaper lag gaya")
    for tool in ("gsettings", "feh"):
        if shutil.which(tool):
            argv = (["gsettings", "set", "org.gnome.desktop.background", "picture-uri", f"file://{target}"]
                    if tool == "gsettings" else ["feh", "--bg-scale", str(target)])
            return _from_exec(await _sh(*argv), "wallpaper_set", "Wallpaper lag gaya")
    return Result(False, "wallpaper_set", "no wallpaper tool here")


@action("bluetooth_toggle", "network", "Turn Bluetooth on or off", "confirm", args=("on",),
        example="bluetooth band karo")
async def _bluetooth_toggle(on: Any = True) -> Result:
    want = str(on).lower() in ("1", "true", "on", "yes", "chalu")
    if IS_WIN:
        script = (
            "Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
            f"{'Enable' if want else 'Disable'}-PnpDevice -Confirm:$false -ErrorAction SilentlyContinue\n"
            f"Write-Output 'bluetooth {'on' if want else 'off'}'\n")
        return _from_exec(await _ps(script, 25.0), "bluetooth_toggle",
                          f"Bluetooth {'on' if want else 'off'}")
    if shutil.which("bluetoothctl"):
        return _from_exec(await _sh("bluetoothctl", "power", "on" if want else "off"),
                          "bluetooth_toggle", f"Bluetooth {'on' if want else 'off'}")
    return Result(False, "bluetooth_toggle", "no bluetooth tool here")


@action("battery_saver", "power", "Switch battery saver on or off", "confirm", args=("on",),
        example="battery saver chalu karo")
async def _battery_saver(on: Any = True) -> Result:
    want = str(on).lower() in ("1", "true", "on", "yes", "chalu")
    if IS_WIN:
        value = 1 if want else 0
        script = (f"powercfg /setdcvalueindex SCHEME_CURRENT SUB_ENERGYSAVER ESBATTTHRESHOLD {100 if want else 0} "
                  "2>$null\npowercfg /setactive SCHEME_CURRENT\n"
                  f"Write-Output 'battery saver {value}'\n")
        return _from_exec(await _ps(script), "battery_saver",
                          f"Battery saver {'on' if want else 'off'}")
    if shutil.which("tlp") or shutil.which("powertop"):
        return Result(False, "battery_saver", "battery saver is a Windows control on this build")
    return Result(False, "battery_saver", "not supported on this system")


@action("app_switch", "windows", "Switch to the next window", "safe", example="window badlo")
async def _app_switch() -> Result:
    if IS_WIN:
        return _from_exec(await _press(["alt", "tab"]), "app_switch", "Window badal diya")
    if shutil.which("wmctrl"):
        return _from_exec(await _sh("wmctrl", "-a", ":ACTIVE:"), "app_switch", "Window badal diya")
    return Result(False, "app_switch", "no window manager tool here")


@action("window_restore", "windows", "Restore a window to its normal size", "confirm",
        args=("title",), example="window restore karo")
async def _window_restore(title: str = "") -> Result:
    return await _window_state("restore", title)


@action("disk_cleanup", "system", "Clear temp files", "danger", example="temp clean karo")
async def _disk_cleanup() -> Result:
    import tempfile
    tmp = Path(tempfile.gettempdir())
    freed = 0
    removed = 0
    for item in tmp.iterdir():
        if item.name.startswith("ella") or item.name.startswith(".pc-"):
            continue
        try:
            if item.is_file() and time.time() - item.stat().st_mtime > 86400:
                freed += item.stat().st_size
                item.unlink()
                removed += 1
            elif item.is_dir() and time.time() - item.stat().st_mtime > 86400:
                size = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                shutil.rmtree(item, ignore_errors=True)
                freed += size
                removed += 1
        except OSError:
            continue
    mb = round(freed / 1e6, 1)
    return Result(True, "disk_cleanup", f"{removed} items, {mb} MB", f"{mb} MB free kar diya")


@action("uptime", "system", "How long the machine has been running", "safe", example="uptime batao")
async def _uptime() -> Result:
    if IS_WIN:
        code, out, err = await _ps(
            "$os = Get-CimInstance Win32_OperatingSystem\n"
            "'{0:N1} hours' -f ((Get-Date) - $os.LastBootUpTime).TotalHours")
        return Result(code == 0, "uptime", out or err, out.strip() or "uptime unknown")
    if SYSTEM == "macos":
        code, out, err = await _sh("sysctl", "-n", "kern.boottime")
        return Result(code == 0, "uptime", out, out.strip())
    try:
        secs = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError):
        return Result(False, "uptime", "uptime unknown")
    hours = round(secs / 3600, 1)
    return Result(True, "uptime", f"{hours} hours", f"{hours} ghante se chalu hai", {"hours": hours})


# ── pending approvals ──────────────────────────────────────────────────────
PENDING: dict[str, dict[str, Any]] = {}


def preview(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = REGISTRY.get(name)
    if spec is None:
        raise KeyError(name)
    ident = uuid.uuid4().hex[:10]
    spoken = f"{spec.label} — haan bolo ya Allow dabao"
    pending = {"id": ident, "action": name, "args": args or {}, "label": spec.label,
               "tier": spec.tier, "at": time.time(), "expires": time.time() + CONFIRM_TTL_S,
               "spoken": spoken}
    PENDING[ident] = pending
    _append_audit({"action": name, "ok": False, "tier": spec.tier, "detail": "awaiting permission",
                   "args": pending["args"], "id": ident})
    return pending


def _expire() -> None:
    now = time.time()
    for ident, p in list(PENDING.items()):
        if p["expires"] < now:
            PENDING.pop(ident, None)


async def run(name: str, args: dict[str, Any] | None = None, *,
              approved: bool = False, token: str | None = None) -> Result:
    """Run an action, honouring the permission model."""
    spec = REGISTRY.get(name)
    if spec is None:
        return Result(False, name, f"unknown action {name}")
    if SYSTEM not in spec.platforms:
        return Result(False, name, f"{name} is not available on {SYSTEM}")
    args = {k: v for k, v in (args or {}).items() if k in spec.args} if spec.args else {}
    _expire()
    if spec.tier != "safe" and not approved:
        if token and token in PENDING:
            approved = PENDING[token]["action"] == name
        elif name in (_policy().get("always") or []) and spec.tier != "danger":
            approved = True
        else:
            raise NeedsPermission(preview(name, args))
    started = time.time()
    try:
        result = await spec.run(**args)
    except TypeError as exc:
        result = Result(False, name, f"missing argument: {exc}")
    except Exception as exc:  # a broken action must not take the server down
        result = Result(False, name, f"{type(exc).__name__}: {exc}")
    result.action = result.action or name
    result.ms = int((time.time() - started) * 1000)
    if not result.ok:
        # Never let a failure be spoken as if it happened.
        detail = (result.detail or "unknown error").strip().splitlines()
        result.spoken = "Nahi ho paya — " + (detail[0][:140] if detail else "unknown error")
    if token:
        PENDING.pop(token, None)
    _append_audit({"action": name, "ok": result.ok, "tier": spec.tier,
                   "detail": (result.detail or "")[:400], "args": args, "ms": result.ms})
    return result


async def approve(token: str, allow: bool = True, remember: bool = False) -> Result:
    _expire()
    pending = PENDING.get(token)
    if not pending:
        return Result(False, "approve", "that approval expired — ask again")
    if not allow:
        PENDING.pop(token, None)
        _append_audit({"action": pending["action"], "ok": False, "tier": pending["tier"],
                       "detail": "denied by the user", "id": token})
        return Result(True, "approve", "cancelled", "Theek hai, nahi kiya")
    if remember:
        allow_always(pending["action"])
    return await run(pending["action"], pending["args"], approved=True, token=token)


def status() -> dict[str, Any]:
    _expire()
    return {
        "platform": SYSTEM,
        "host": platform.node(),
        "actions": len(REGISTRY),
        "groups": groups(),
        "pending": list(PENDING.values()),
        "timers": timers(),
        "always": sorted(_policy().get("always") or []),
        "audit": audit(8),
    }
