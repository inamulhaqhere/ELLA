"""A clause drifts off the flat note by the same amount on every layer.

`clause_drift` in server/tts.py walks `text[:120]` as code points. The panel's
`clauseDrift()` and the phone's walked a JS string as UTF-16 code units, so any
clause with a mark in it — an emoji is two units and one code point — hashed a
different value and came out at a different pitch: "Theek hai yaar 😊 dekhti
hoon" drifted -0.2217 on the panel against the server's -0.1419, a third of a
semitone apart, on the wrong syllable of the same line.
"""
import json
import pathlib
import subprocess

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

LINES = [
    "Theek hai yaar \U0001F60A dekhti hoon",
    "Aaj mausam acha hai \U0001F338",
    "Haan bilkul theek hai",
    "Suniye: kal subah chalein?",
]


def _grab(src: str, name: str, close: str) -> str:
    start = src.index(f"function {name}(")
    end = src.index(close, start)
    return src[start:end + len(close)]


def _js_drift(src: str, close: str, strip_types: bool) -> list:
    body = _grab(src, "clauseDrift", close)
    if strip_types:
        body = body.replace(": number", "").replace(": string", "")
    script = (body + "\nconst lines = " + json.dumps(LINES) + ";\n"
              "console.log(JSON.stringify(lines.map((t, i) => clauseDrift(t, i))));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _server() -> list:
    return [tts.clause_drift(line, i) for i, line in enumerate(LINES)]


@pytest.mark.parametrize("src,close,strip", [(PANEL, "\n  }", False), (PHONE, "\n}", True)])
def test_both_clients_drift_like_the_server(src, close, strip):
    assert _js_drift(src, close, strip) == pytest.approx(_server(), abs=1e-9)


def test_a_mark_no_longer_moves_the_drift():
    """The line the layers disagreed on, kept as the proof of the fix."""
    marked, plain = LINES[0], "Theek hai yaar dekhti hoon"
    assert tts.clause_drift(marked, 0) != tts.clause_drift(plain, 0)
    assert _js_drift(PANEL, "\n  }", False)[0] == pytest.approx(tts.clause_drift(marked, 0), abs=1e-9)
