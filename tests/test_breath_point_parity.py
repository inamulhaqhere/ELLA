"""The breath comma lands at the same word on all three layers, marks and all.

The panel is handed the spoken text, so `humanised()`'s 70-character comma falls
55% of the way through the words she says. The phone and the server measured the
*written* line for the insertion point, so a mark in the middle pushed the comma
a word or two late: "…aur aapko bata deti hoon ki kya karna hai 😊 theek hai na"
took it after "deti" there and after "bata" on the panel.

`breath_point()` in `server/tts.py` and `breathPoint()` in `web/src/voice.ts`
now walk both lines word by word — the spoken length decides the point, the
written line keeps the marks — so the comma falls on the same word everywhere.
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

PLAIN = "Theek hai main abhi dekh rahi hoon aur aapko bata deti hoon ki kya karna hai theek hai na"
EMOJI = "Theek hai main abhi dekh rahi hoon aur aapko bata deti hoon ki kya karna hai 😊 theek hai na"
MARKED = "**Theek hai** main abhi dekh rahi hoon aur aapko bata deti hoon ki kya karna hai theek hai na"
CUT = "bata"


def _function(src: str, name: str) -> str:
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
    return src[i:src.index(end, i) + len(end)]


def _plain(block: str) -> str:
    return re.sub(r":\s*(string|number|Record<[^>]*>)", "", block)


def _panel_script() -> str:
    src = PANEL.read_text()
    return "\n".join([
        _function(src, "humanised"),
        _const(src, "const ACRONYMS = {", "};"),
        re.search(r"const EXT = '[^']*';", src).group(0),
        _const(src, "const KNOWN_TAGS = new Set([", "]);"),
        re.search(r"const isKnownTag = \(t\) =>[^\n]*;", src).group(0),
        _function(src, "spokenText"),
    ])


def _phone_script() -> str:
    src = PHONE.read_text()
    return "\n".join(_plain(b) for b in [
        _const(src, "const SOUNDABLE", ");"),
        _const(src, "const ACRONYMS", "};"),
        _const(src, "const SPOKEN_FRACTIONS", "};"),
        _const(src, "const MONTHS", "];"),
        _function(src, "spokenDate"),
        _function(src, "speaksAloud"),
        _function(src, "heardLength"),
        _function(src, "breathPoint"),
        _function(src, "humanised"),
    ])


def _run(script: str, expr: str):
    out = subprocess.run(["node", "-e", script + f"\nconsole.log(JSON.stringify({expr}));"],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _panel(text: str) -> str:
    return _run(_panel_script(), f"humanised(spokenText({json.dumps(text)}))")


def _phone(text: str) -> str:
    return _run(_phone_script(), f"humanised({json.dumps(text)})")


def _cut(soft: str) -> str:
    """The word the comma is attached to, as it is said."""
    heard = tts.speakable(soft)
    return heard.split(",")[0].split()[-1]


@pytest.mark.parametrize("text", [PLAIN, EMOJI, MARKED])
def test_the_breath_comma_falls_on_the_same_word(text):
    assert _cut(_panel(text)) == _cut(_phone(text)) == _cut(tts.clause_softener(text)) == CUT


def test_a_mark_does_not_move_the_comma():
    """The spoken point decides it: a mark before or inside the line changes nothing."""
    assert _cut(_phone(EMOJI)) == _cut(_phone(PLAIN))
    assert tts.breath_point(EMOJI) == tts.breath_point(PLAIN)


def test_the_comma_is_still_55_percent_of_the_way_through():
    assert tts.breath_point(PLAIN) == PLAIN.index("bata") + len("bata")
    assert len(tts.speakable(tts.clause_softener(PLAIN))) == len(PLAIN) + 1


def test_a_line_with_its_own_stop_keeps_it():
    text = "Theek hai, main abhi dekh rahi hoon aur aapko bata deti hoon ki kya karna hai theek hai na"
    assert tts.clause_softener(text) == text
