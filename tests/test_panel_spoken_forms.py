"""What the panel says, checked against what the server says.

The panel and the server each carry the rule set that turns written text into
words. A rule that sits below another rule which already rewrote the text never
runs, so the two voices disagree without any test going red — that is how
"15/12/2026" and "1/2 cup" were read out as "slash" on the panel while the
server said them properly.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from server import tts

ROOT = Path(__file__).resolve().parents[1]


def _js_function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _panel(src: str) -> str:
    """The panel's text cleanup, callable from node with its small neighbours,
    each taken from the file itself so the test cannot drift from the app."""
    tags = re.search(r"const KNOWN_TAGS = new Set\(\[(.*?)\]\);", src, re.S).group(1)
    known = re.search(r"const isKnownTag = .*;", src).group(0)
    ext = re.search(r"const EXT = ([^;]+);", src).group(1)
    acronyms = re.search(r"const ACRONYMS = \{(.*?)\n  \};", src, re.S).group(1)
    return (f"const KNOWN_TAGS = new Set([{tags}]);\n{known}\n"
            f"const EXT = {ext};\n"
            f"const ACRONYMS = {{{acronyms}}};\n"
            f"{_js_function(src, 'spokenText')}")


def _said_by_panel(text: str) -> str:
    script = _panel((ROOT / "js" / "voice.js").read_text()) + f"""
console.log(JSON.stringify(spokenText({json.dumps(text)})));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("text", [
    "Chhutti 15/12/2026 se hai",
    "1/2 cup chai pi lo",
    "3/4 waqt nikal gaya",
    "25°C bahar hai",
    "₹500 bache hain",
    "1,00,000 rupaye",
])
def test_the_panel_says_what_the_server_says(text):
    assert _said_by_panel(text) == tts.speakable(text)


def test_a_date_and_a_fraction_are_words_on_the_panel():
    """The panel's path rule ("a/b" -> "a slash b") ran before the date and the
    fraction rules, so both were unreachable there and only there."""
    said = _said_by_panel("Chhutti 15/12/2026 se hai")
    assert "15 December 2026" in said and "slash" not in said
    assert "half cup chai" in _said_by_panel("1/2 cup chai pi lo")


def test_a_path_on_the_panel_still_keeps_its_slashes_apart():
    """The fix must not cost a real path its words: "js/voice.js" is a folder."""
    said = _said_by_panel("js/voice.js kholo")
    assert "js slash voice dot js" in said


def test_a_folder_path_is_said_the_same_on_both_layers():
    """The server dropped the "slash" between the folders of a path."""
    for text in ["js/voice.js kholo", "src/app.js dekho"]:
        assert _said_by_panel(text) == tts.speakable(text), text
    said = tts.speakable("server/tts.py dekho")
    assert said.startswith("server slash ") and "dot py" in said


def test_a_home_path_is_a_place_on_both_layers():
    """The clients said "your project folder"; the server read the tilde out."""
    for text in ["~/ella/app.js kholo", "~/.mlai/settings.json"]:
        assert _said_by_panel(text) == tts.speakable(text), text
        assert "your project folder" in tts.speakable(text)

