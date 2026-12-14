"""The short line's lean is measured on the clause as written, on all three.

`shape()` in js/voice.js measured its pace on `shortLine` (the clause as written)
but its breath on `spoken` — the humanised line, which carries the "…" that
`humanised()` appends. A 25-letter clause therefore came out at 26 characters and
lost the +0.10 the phone (`said.length < 26`) and the server (`len(tail) < 26`)
gave it: "abhi thoda kaam baaki hai" breathed 0.6834 on the panel against 0.7834
for the same sentence one letter shorter. Both measures now read the clause as
written, so the two lengths breathe the same on every layer.
"""
import json
import pathlib
import subprocess

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

SHORT = "abhi thoda kaam baaki hai"        # 25 letters: the one length that split
SHORTER = "main kal subah aata hoon"       # 24 letters: short on both measures
LONG = "kal subah ghar aa jaunga theek hai"  # over the 26-letter line


def _block(src, marker):
    i = src.index(marker)
    j = src.index("{", i)
    depth = 0
    while j < len(src):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        j += 1
        if depth == 0:
            return src[i:j]
    raise AssertionError(f"unbalanced braces in {marker}")


def _panel_shape(lines):
    names = ("hash", "clauseDrift", "wobble", "intensityArc", "clausePitchOffset",
             "humanised", "shape")
    sets = "".join(line + "\n" for line in PANEL.splitlines()
                   if line.strip().startswith(("const SOFT_FEELINGS", "const PUSHED_FEELINGS",
                                               "const CLIPPED_FEELINGS")))
    body = "\n".join([_block(PANEL, "const EMOTIONS = {"), _block(PANEL, "const CLAUSE_PITCH = {")]
                    + [_block(PANEL, f"function {n}(") for n in names])
    script = ("const clamp = (v, a, b) => Math.max(a, Math.min(b, v));\n" + sets + body
              + "\nconst cfg = {intensity: 1, humanise: true, pace: 1, pitch: 0, breath: 0};\n"
              + "console.log(JSON.stringify(" + json.dumps(lines)
              + ".map(s => shape(s, 'warm', cfg, 0, 1, 1).breath)));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _server_breath(line):
    return tts.clause_delivery(line, 0, 1, base=tts.Delivery(pitch=0.0, pace=1.0, breath=0.0)).breath


def test_the_panel_leans_in_on_both_lengths():
    short, shorter, long = _panel_shape([SHORT, SHORTER, LONG])
    assert short == pytest.approx(shorter, abs=1e-9), (short, shorter)
    # A long line leans in by neither step: no short lean (0.10) and no "…" for the
    # trailing thought (0.30).
    assert short - long == pytest.approx(0.40, abs=1e-9)


def test_the_server_leans_in_on_both_lengths():
    assert _server_breath(SHORT) == pytest.approx(_server_breath(SHORTER), abs=1e-9)
    assert _server_breath(SHORT) - _server_breath(LONG) == pytest.approx(0.40, abs=1e-9)


def test_the_panel_measures_the_clause_as_written():
    assert "shortLine && !exclaim ? 0.10 : 0" in PANEL
    assert "spoken.trim().length < 26" not in PANEL
    assert "heardLength(said) < 26" in PHONE
