"""Gemini's lift and settle follow the clause, at the panel's own threshold.

`geminiDirection` in js/voice.js asks the clause's own swing `>= 0.15` — the
clause's pitch without the character's height. The server asked `p.pitch >= 1`
on the *combined* pitch, which carries the character's height: Night sits at
-2, so every Night clause was told "settling at the end" and a question at
+1.2 came out at -0.8 and never lifted. The clause's swing is kept apart now
(`clause_pitch`) and both sides read it through the same gate.
"""
import pathlib
import re

from server import tts

PANEL = (pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()


def _panel_thresholds() -> tuple[float, float]:
    m = re.search(r"swing >= ([\d.]+)\) bits\.push\('lifting", PANEL)
    n = re.search(r"swing <= -([\d.]+)\) bits\.push\('settling", PANEL)
    assert m and n, "the panel's Gemini pitch gate moved"
    return float(m.group(1)), float(n.group(1))


def _said(name: str, **d) -> str:
    return tts.gemini_direction(tts.preset(name, tts.Delivery(**d)))


def test_a_question_lifts_even_from_the_lowest_character():
    up, _ = _panel_thresholds()
    assert up == 0.15
    text = _said("night", pitch=1.2)
    assert "lifting at the end, as a question" in text
    assert "settling" not in text


def test_the_height_alone_never_settles_a_line():
    _, down = _panel_thresholds()
    assert down == 0.15
    assert "settling" not in _said("night")


def test_a_closing_line_settles():
    assert "settling at the end, unhurried" in _said("warm", pitch=-0.3)


def test_a_hair_of_drift_is_not_a_question():
    assert "lifting" not in _said("warm", pitch=0.1)
