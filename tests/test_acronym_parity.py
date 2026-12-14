"""An identifier and a known acronym are said the same on every layer.

The panel's `spokenText()` has always split snake_case and camelCase and then
read a known acronym as letters, so "db" is said "database", "api" is "A P I"
and "useState" is two words. The server and the phone carried the snake rule
only (the phone carried none of the three), so the same reply reached the voice
as "appy", "db" and a single run of "useState". The two tables are now the
panel's own, verbatim, in the same order of rules.
"""
import json
import pathlib
import re
import subprocess

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

LINES = [
    "api aur url",
    "useState aur setState theek hai",
    "useApi ke andar setState theek hai",
    "db me save karo",
    "env file me kya hai",
    "tts aur stt",
    "json aur yaml",
    "ssh se login",
    "my_var aur other_key",
    "90F aur 4GB",
    "**Done** yaar, `npm run build` chal gaya",
]


def _block(src, marker):
    i = src.index(marker)
    depth, k = 0, src.index("{", i)
    while k < len(src):
        depth += {"{": 1, "}": -1}.get(src[k], 0)
        k += 1
        if depth == 0:
            return src[i:k]
    raise AssertionError(f"unbalanced braces in {marker}")


def _node(script):
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _panel(lines=LINES):
    ext = PANEL[PANEL.index("const EXT ="):]
    ext = ext[:ext.index("\n") + 1]
    body = _block(PANEL, "const ACRONYMS = {") + "\n" + ext + _block(PANEL, "function spokenText(")
    return _node(body + "\nconsole.log(JSON.stringify(" + json.dumps(lines)
                 + ".map(spokenText)));")


def _phone(lines=LINES):
    src = PHONE[PHONE.index("const ACRONYMS"):]
    src = src[:src.index("\n};") + 3].replace(": Record<string, string>", "")
    months = PHONE[PHONE.index("const MONTHS ="):]
    months = months[:months.index("];") + 2]
    said = _block(PHONE, "function speaksAloud(").replace("(text: string)", "(text)")
    return _node(src + "\n" + months + "\n" + _block(PHONE, "function spokenDate(")
                 + "\n" + said + "\nconsole.log(JSON.stringify(" + json.dumps(lines)
                 + ".map(speaksAloud)));")


def _panel_table():
    body = _block(PANEL, "const ACRONYMS = {")
    return dict(re.findall(r"(\w+):\s*'([^']*)'", body, re.S))


def _phone_table():
    src = PHONE[PHONE.index("const ACRONYMS"):]
    src = src[:src.index("\n};")]
    return dict(re.findall(r'(\w+):\s*"([^"]*)"', src, re.S))


def test_the_table_is_the_panels_on_every_layer():
    panel = _panel_table()
    assert panel, "the panel's ACRONYMS did not parse"
    assert tts.ACRONYMS == panel
    assert _phone_table() == panel


def test_all_three_say_a_line_the_same_way():
    for line, panel, phone in zip(LINES, _panel(), _phone()):
        assert panel == tts.speakable(line), line
        assert phone == tts.speakable(line), line


def test_a_known_acronym_is_letters_not_a_word():
    assert tts.speakable("api aur url") == "A P I aur U R L"
    assert tts.speakable("db me save karo") == "database me save karo"
    assert tts.speakable("env file me kya hai") == "environment file me kya hai"


def test_camel_case_is_two_words_and_a_digit_is_not():
    assert tts.speakable("useState aur setState theek hai") == "use State aur set State theek hai"
    # A number against a unit letter is not camelCase on any layer.
    assert tts.speakable("90F") == "90F"
    assert "use State" in _panel(["useState"])[0]
    assert "90F" in _panel(["90F"])[0]
