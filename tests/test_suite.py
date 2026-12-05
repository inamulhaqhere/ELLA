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
