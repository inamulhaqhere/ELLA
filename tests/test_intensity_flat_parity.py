"""Her character's intensity is the same setting in every layer.

The panel sends the character's `intensity` exactly as the preset carries it
(`shape()` returns `cfg.intensity`, `js/api.js` passes it through) and the server
folds that number into `style` and `softening` (`_apply` in server/tts.py). The
phone multiplied it by the clause arc, so the same character changed style four
times inside one reply there while the panel and the server used one value — the
character's setting scaled by where the clause fell, which `clause_arc` says the
arc never does (it scales the clause's own lift and settle).
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()


def _phone_line() -> str:
    for line in PHONE.splitlines():
        if re.match(r"\s*intensity: clamp\(", line):
            return line
    raise AssertionError("the phone's delivery intensity line is gone")


def test_the_phone_sends_the_characters_intensity_unscaled():
    line = _phone_line()
    assert "mood.intensity" in line
    assert "arc" not in line, line
    assert line.strip() == "intensity: clamp(mood.intensity, 0, 1),"


def test_the_panel_sends_the_characters_intensity_unscaled():
    body = PANEL[PANEL.index("function shape("):]
    body = body[:body.index("\n  }\n")]
    assert "const intensity = cfg.intensity;" in body
    assert "intensity, profile, intensity" not in body
    assert re.search(r"return \{ text: spoken, pace, pitch, drift, breath, emotion: emo, "
                     r"profile, intensity \};", body), body[-300:]
