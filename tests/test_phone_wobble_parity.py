"""The phone is never mechanically identical either.

`wobble()` in js/voice.js gives every line a fixed micro-variation (−0.5..0.5,
from the line's own hash, so a replayed clause sounds the same twice): pace by
±3%, the gap by ±40 ms plus a flat 20 ms. The phone had neither, so the same
line repeated at exactly the same pace and every gap came out the same length,
20 ms shorter than the panel's.
"""
import json
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

LINES = ["Theek hai yaar", "Haan", "Aa jao?", "Chal theek hai, dekh leti hoon"]


def _js(src: str, close: str, strip_types: bool) -> list:
    def body(name: str) -> str:
        start = src.index(f"function {name}(")
        end = src.index(close, start)
        return src[start:end + len(close)]

    script = (body("hash") + "\n" + body("wobble") + "\n"
              + "const lines = " + json.dumps(LINES) + ";\n"
              "console.log(JSON.stringify(lines.map("
              "t => [wobble(t, 'pace'), wobble(t, 'pause')])));")
    if strip_types:
        script = script.replace(": number", "").replace(": string", "")
        script = script.replace("(h >>> 0).toString(36)", "(h >>> 0).toString(36)")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_phone_wobbles_exactly_what_the_panel_wobbles():
    assert _js(PHONE, "\n}", True) == _js(PANEL, "\n  }", False)


def test_the_phone_jitters_its_pace_and_pads_its_gap():
    assert '* (1 + wobble(clause, "pace") * 0.03), 0.6, 1.4)' in PHONE
    gap = PHONE[PHONE.index("async function gap("):]
    gap = gap[:gap.index("\n}")]
    assert 'const ms = c.pause + wobble(c.delivery.text, "pause") * 40 + 20;' in gap
    assert "ms - 130" in gap and "setTimeout(r, ms)" in gap
    # The panel's own two numbers, so neither side can drift alone.
    assert "wobble(shaped.text, 'pause') * 40 + 20" in PANEL
    assert "* 0.03" in PANEL
