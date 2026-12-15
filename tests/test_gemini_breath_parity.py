"""Gemini's "breathy" follows the clause, at the panel's own 0.6.

`geminiDirection` in js/voice.js asks `shaped.breath > 0.6` — how close this
clause is said. The server asked `p.softening > 0.6`, a different quantity that
starts from the character's base: Night (softening 0.62) was told "breathy" on
every clause however it was shaped, and a drawn-in line of any other character
never was. The clause's own breath is kept on the preset now (`clause_breath`).
"""
import pathlib
import re

from server import tts

PANEL = (pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()


def _panel_threshold() -> float:
    m = re.search(r"shaped\.breath > ([\d.]+)\) bits\.push\('breathy", PANEL)
    assert m, "the panel's Gemini breath gate moved"
    return float(m.group(1))


def _said(character: str, breath: float) -> str:
    d = tts.clause_delivery("Theek hai.", 0, 1, tts.Delivery(emotion="warm", breath=breath))
    return tts.gemini_direction(tts.preset(character, d))


def test_the_threshold_is_the_panels():
    assert _panel_threshold() == 0.6


def test_a_close_clause_is_breathy_whatever_the_character():
    for character in ("night", "warm", "playful"):
        assert "breathy" in _said(character, 0.9), character


def test_a_far_clause_is_not_breathy_whatever_the_character():
    for character in ("night", "warm", "playful"):
        assert "breathy" not in _said(character, 0.1), character


def test_the_characters_base_alone_does_not_make_it_breathy():
    p = tts.preset("night")  # softening 0.62, no clause breath
    assert p.softening > 0.6 and p.clause_breath == 0.0
    # The gate appends the bare word "breathy" as its own last item in the
    # comma list; seductive's sentence only describes the voice as "breathy"
    # inside its own words. With the gate shut, the steer must end at the
    # sentence's own colon tail — nothing added after it.
    steer = tts.gemini_direction(p)
    assert steer.endswith("a little slower than normal: ")
    assert not steer.endswith("breathy: ")
