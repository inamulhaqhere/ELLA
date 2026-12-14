"""The phone's browser voice says a symbol the way the other two layers do.

`speaksAloud()` in web/src/voice.ts is the phone's copy of the panel's and the
server's text cleanup. It was missing the three comparison symbols and the
run-of-dots rule, so "≥ 5 log" and "Theek hai......... phir" reached the browser
engine as raw marks there while the panel and the server spoke "at least" and a
single pause.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from server import tts

ROOT = Path(__file__).resolve().parents[1]
PHONE = ROOT / "web" / "src" / "voice.ts"


def _js_function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _const_block(src: str, name: str) -> str:
    start = src.index(f"const {name}")
    i = src.index("{", start) if "{" in src[start:src.index(";", start)] else src.index("(", start)
    end = src.index(";", i)
    return src[start:end + 1]


def _phone_script() -> str:
    """The phone's cleanup, callable from node, taken from the file itself."""
    src = PHONE.read_text()

    def plain(block: str) -> str:
        return re.sub(r":\s*string\b", "", block).replace(", true as const", ", true")

    soundable = plain(_const_block(src, "SOUNDABLE"))
    soundable = soundable.replace(
        "const SOUNDABLE: Record<string, true> = Object.fromEntries(",
        "const SOUNDABLE = Object.fromEntries(")
    fractions = plain(_const_block(src, "SPOKEN_FRACTIONS"))
    months = re.search(r"const MONTHS = \[.*?\];", src, re.S).group(0)
    acronyms = plain(_const_block(src, "ACRONYMS"))
    date = plain(_js_function(src, "spokenDate"))
    said = plain(_js_function(src, "speaksAloud"))
    return "\n".join([soundable, fractions, months, acronyms, date, said])


def _phone(text: str) -> str:
    script = _phone_script() + f"""
console.log(JSON.stringify(speaksAloud({json.dumps(text)})));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


@pytest.mark.parametrize("text", [
    "Kam se kam \u2265 5 log aaye",
    "Max \u2264 200 mehnga hai",
    "Ghar \u2248 10 minute",
    "Theek hai......... phir batao",
    "Suno... ruko\u2026.. main aayi",
    "1.5 ghanta lagega",
])
def test_the_phone_says_what_the_server_says(text):
    assert _flat(_phone(text)) == _flat(tts.speakable(text))


def test_a_comparison_symbol_is_words_on_the_phone():
    assert "at least" in _phone("\u2265 5 log aaye")
    assert "at most" in _phone("\u2264 200")
    assert "about" in _phone("\u2248 10 minute")


def test_a_run_of_dots_is_one_pause_on_the_phone():
    assert _phone("Theek hai......... phir batao").count("\u2026") == 1


def test_a_decimal_is_left_alone_by_the_dot_rule():
    assert "1.5" in _phone("1.5 ghanta lagega")


@pytest.mark.parametrize("text", ["50+ log", "a+b", "+91 98765 43210"])
def test_a_plus_is_a_word_on_both_layers(text):
    """Both clients said "plus" and the server left the mark standing."""
    assert _flat(tts.speakable(text)) == _flat(_phone(text))
    assert "plus" in tts.speakable(text)



@pytest.mark.parametrize("text", [
    "**Yaad** rakhna",
    "## Aaj ka kaam",
    "- pehla kaam\n- doosra kaam",
    "1. subah\n2. shaam",
    "*dheere* bolna",
    "| Naam | Kaam |\n|---|---|\n| ELLA | sunna |",
    "File `~/ella/app.js` kholo",
])
def test_the_phone_strips_markdown_like_the_server(text):
    """A reply is markdown; the browser voice must not say "asterisk"."""
    said = _flat(_phone(text))
    for mark in ("**", "##", "| ", "*", "#"):
        assert mark not in said, (text, said)


def test_a_table_row_becomes_its_cells_on_the_phone():
    said = _flat(_phone("| Naam | Kaam |\n|---|---|\n| ELLA | sunna |"))
    assert "Naam, Kaam" in said and "ELLA, sunna" in said


def test_a_home_path_is_a_folder_on_the_phone():
    assert "your project folder" in _phone("File `~/ella/app.js` kholo")



@pytest.mark.parametrize("text", ["ELLA.js file kholo", "js/voice.js padho"])
def test_a_file_name_is_a_name_on_the_phone(text):
    """The panel and the server said "dot" and "slash"; the phone handed the
    browser the raw "ELLA.js" and "js/voice.js"."""
    said = _flat(_phone(text))
    assert said == _flat(tts.speakable(text)), (text, said)


def test_a_folder_path_with_no_file_is_a_place_on_the_phone():
    """The panel says "server slash T T S": the slash is a word, and the folder
    name goes through the same acronym table as the rest of the line — the old
    expected text here ("server slash tts") was the phone's own output, not the
    panel's. The server keeps a bare word pair's slash (pinned: "and/or"), so the
    two clients are the pair compared here."""
    assert _phone("server/tts me hai") == "server slash T T S me hai"


def test_a_slash_between_digits_is_left_for_the_date_and_amount_rules():
    assert _phone("15/12/2026 ko aana") == "15 December 2026 ko aana"
    assert "slash" not in _phone("24/7 online hoon")
