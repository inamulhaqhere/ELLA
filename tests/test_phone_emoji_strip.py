"""The phone says the marks the panel and the server throw away.

`speaksAloud` in web/src/voice.ts stripped tags, links and markdown but not
emoji, so "Shiv Raa ji ❤️ pyar" handed the browser engine a literal "❤️" and it
said "red heart" mid-line, where `speakable()` in server/tts.py and the panel's
clean both drop the mark and keep the words.
"""
import pathlib
import re

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PHONE = ROOT / "web" / "src" / "voice.ts"


def test_the_phone_carries_the_panels_strip_rule():
    text = PHONE.read_text()
    assert "1F300-\\u{1FAFF}" in text or "1F300" in text, "strip rule missing"
    assert "1F300" in text and "2600" in text and "FE0F" in text


def test_the_server_and_panel_say_the_words_not_the_mark():
    for line, expected in (
        (" Shiv Raa ji ❤️ pyar", "Shiv Raa ji pyar"),
        ("kya hua 😢", "kya hua"),
    ):
        spoken = tts.speakable(line)
        assert spoken.strip() == expected, spoken
