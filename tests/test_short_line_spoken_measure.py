"""A short line is short by what she says, not by the marks around it.

"achha 👍👍 theek hai bilkul" is 22 characters spoken, 25 code points written
and 27 UTF-16 units in the browser. The panel is handed the spoken text before
it shapes anything, so it quickened the line and warmed it with a "…". The phone
counted the written clause and read 27 — a long line — so that one line came out
slower and cooler there than on the panel. The server had the other half of the
same fault: "**achha theek hai yaar abhi**" is 29 written and 25 spoken, so its
3% short-line quickening skipped a line the panel quickened.

A line of 22 characters sounds short however it is typed, so all three now
measure the spoken form: the phone's `heardLength()` (and `humanised()` with it),
the server's `short` in `clause_delivery()`, and `clause_softener()` on both.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from server import tts

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"
PHONE = ROOT / "web" / "src" / "voice.ts"

MARKED = "**achha theek hai yaar abhi**"
SPOKEN = "achha theek hai yaar abhi"
EMOJI_LINE = "main abhi aa rahi hoon 😊😊"


def _js_function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _const(src: str, marker: str, end: str) -> str:
    i = src.index(marker)
    j = src.index(end, i)
    return src[i:j + len(end)]


def _plain(block: str) -> str:
    return re.sub(r":\s*(string|number|Record<[^>]*>)\b", "", block)


def _panel_script() -> str:
    src = PANEL.read_text()
    return "\n".join([
        _js_function(src, "humanised"),
        _const(src, "const ACRONYMS = {", "};"),
        re.search(r"const EXT = '[^']*';", src).group(0),
        _const(src, "const KNOWN_TAGS = new Set([", "]);"),
        re.search(r"const isKnownTag = \(t\) =>[^\n]*;", src).group(0),
        _js_function(src, "spokenText"),
    ])


def _phone_script() -> str:
    src = PHONE.read_text()
    return "\n".join([
        _plain(_const(src, "const SOUNDABLE", ");")),
        _plain(_const(src, "const ACRONYMS", "};")),
        _plain(_const(src, "const SPOKEN_FRACTIONS", "};")),
        _const(src, "const MONTHS", "];"),
        _plain(_js_function(src, "spokenDate")),
        _plain(_js_function(src, "speaksAloud")),
        _plain(_js_function(src, "heardLength")),
        _plain(_js_function(src, "humanised")),
    ])


def _run(script: str, expr: str):
    out = subprocess.run(
        ["node", "-e", script + f"\nconsole.log(JSON.stringify({expr}));"],
        capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _panel_humanised(text: str) -> str:
    return _run(_panel_script(), f"humanised(spokenText({json.dumps(text)}))")


def _phone_humanised(text: str) -> str:
    return _run(_phone_script(), f"humanised({json.dumps(text)})")


def test_the_phone_counts_the_line_she_says():
    # 27 UTF-16 units written, 22 spoken: both emoji and both spaces go.
    assert _run(_phone_script(), f"{json.dumps('achha 👍👍 theek hai bilkul')}.length") == 27
    assert _run(_phone_script(), f"heardLength({json.dumps('achha 👍👍 theek hai bilkul')})") == 22


@pytest.mark.parametrize("text", [EMOJI_LINE, "**Haan**",
                                  "Theek hai yaar 😊 abhi", "**Theek hai na**"])
def test_a_short_line_is_softened_on_all_three_layers(text):
    panel = _panel_humanised(text)
    phone = _phone_humanised(text)
    server = tts.clause_softener(text)
    assert tts.speakable(panel) == tts.speakable(phone) == tts.speakable(server), text


def test_the_emoji_line_keeps_its_softener_on_the_phone():
    """It used to be 30 units written on the phone and skip the "…" there."""
    assert _phone_humanised(EMOJI_LINE) == "main abhi aa rahi hoon 😊😊…"
    assert tts.speakable(_phone_humanised(EMOJI_LINE)).endswith("…")


def test_a_marked_line_is_shaped_as_short_on_the_server():
    """The 3% short-line quickening follows the spoken length, not the marks."""
    assert len(MARKED) >= 26 > len(SPOKEN)
    for marked, spoken in ((MARKED, SPOKEN), ("**haan chalo**", "haan chalo")):
        a = tts.clause_delivery(marked, 1, 3).pace
        b = tts.clause_delivery(spoken, 1, 3).pace
        assert abs(a - b) / b < 0.02, (marked, a, b)


def test_the_phone_uses_the_heard_length_for_the_short_line():
    """The rule `short` in contour() reads, pinned as the source line it is."""
    src = PHONE.read_text()
    assert "const short = heardLength(said) < 26;" in src
    assert "heard.length < 26" in src and "heard.length > 70" in src
