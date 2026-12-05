"""The repo's suites are standalone scripts that print ALL PASS. This runs them
under pytest so `python -m pytest -q` covers the same two checks a human runs."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def _run(script: str) -> str:
    out = subprocess.run([PY, str(ROOT / "tests" / script)], cwd=ROOT,
                         capture_output=True, text=True, timeout=180)
    body = out.stdout + out.stderr
    assert out.returncode == 0, f"{script} exited {out.returncode}\n{body}"
    assert "ALL PASS" in body, f"{script} did not report ALL PASS\n{body}"
    return body


def test_websocket_protocol():
    body = _run("ws_two_clients.py")
    assert "PASS replay ordered and deduped" in body


def test_agents_eval():
    body = _run("agents_eval.py")
    assert "accuracy 5/5" in body, body


def test_setup_card_waits_for_idle():
    """The first-run card is a modal, so it covers whatever sits under it. On a
    fixed 1.2 s delay after load it landed on top of the owner's first tap and
    the tab they aimed at never took the click. It must open only after the
    panel has been still, and any interaction must restart that wait."""
    src = (ROOT / "js" / "wizard.js").read_text(encoding="utf-8")
    assert "const IDLE_MS" in src, "the setup card has no idle window"
    assert "clearTimeout(idleTimer)" in src, "an interaction does not restart the wait"
    assert "window.addEventListener(ev, armIdle" in src, "interactions are not observed"
    fixed = "setTimeout(() => { try { open(false); } catch (_) {} }, 1200)"
    assert fixed not in src, "the setup card is back on a fixed delay after load"
