"""A short line runs, on the panel too.

`"Haan."` and `"Chalo."` are said 3% quicker by the server's `clause_delivery`
(`0.97 if short else 1.0`) and by the phone's `contour` (`short ? 0.97 : 1`).
The panel's `shape()` multiplied the character's pace, the feeling's, the closing
decay, the jitter and the mark's bend — and stopped there, so every short line
was the one place she slowed down instead of picking up. All three now measure
the same thing: the line she says, under 26 characters, measured without its
closing quotes (the phone's `said`, read through `heardLength()`).
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()
SERVER = (ROOT / "server" / "tts.py").read_text()


def test_all_three_quickened_a_short_clause():
    assert "* (shortLine ? 0.97 : 1), 0.6, 1.4)" in PANEL
    assert "(short ? 0.97 : 1)" in PHONE
    assert "* (0.97 if short else 1.0)" in SERVER


def test_all_three_measure_short_the_same_way():
    """Under 26 characters, on the clause with its closing quotes removed."""
    assert ("const shortLine = String(clause || '').trim()"
            ".replace(/[)\\]\"'”’»]+$/, '').length < 26;") in PANEL
    assert "const said = clause.trim().replace(/[)\\]\"'”’»]+$/, \"\");" in PHONE
    assert "const short = heardLength(said) < 26;" in PHONE
    assert "len(speakable(tail)) < 26" in SERVER


def test_the_character_and_the_feeling_still_hold_the_pace():
    """The quicken is a factor, not a replacement: a short Studio line stays
    faster than a short Night one, and a tired short line stays slower than a
    focused one."""
    index = PANEL.index("const pace = clamp(")
    line = PANEL[index:PANEL.index(";", index)]
    for term in ("(cfg.pace || 1)", "(profile.pace || 1)", "decay", "jitter", "bend"):
        assert term in line, term
