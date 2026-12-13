"""The browser voice is pitched by the panel's own semitones, not six times them.

`shaped.pitch` is in semitones: the server's unit, and what the panel's contour
(+1.2 on a question, -0.8 on the last clause), its feeling table and its clause
drift all produce. `SpeechSynthesisUtterance.pitch` is a ratio around 1, so the
only faithful conversion is 2^(semitones / 12). The panel used
`1 + shaped.pitch * 0.4`, which made a question's 1.2 semitones a ratio of 1.48
(6.8 semitones up) and a closing -0.9 a ratio of 0.64 (-7.6 down): the browser
fallback bent every line several times harder than ElevenLabs or MiniMax were
told to.

The phone's browser voice uses the same conversion: its `c.delivery.pitch` is
already in semitones, so it adds the character height and converts once
(`tests/test_phone_browser_pitch.py`).
"""
import math
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"


def _panel_pitch_line() -> str:
    text = PANEL.read_text()
    m = re.search(r"u\.pitch = (.+);", text)
    assert m, "the panel's browser pitch line is gone"
    return m.group(1)


def test_the_browser_pitch_is_the_semitone_ratio():
    line = _panel_pitch_line()
    assert "Math.pow(2, shaped.pitch / 12)" in line, line
    assert "shaped.pitch * 0.4" not in line, line


def test_the_bounds_did_not_change():
    assert "0.4" in _panel_pitch_line()
    assert "1.8" in _panel_pitch_line()


def test_the_conversion_round_trips_the_panels_own_values():
    """The semitones the panel shapes come back out unchanged."""
    for semitones in (-0.9, -0.8, 0.0, 1.2, 1.45):
        ratio = 2 ** (semitones / 12)
        assert abs(12 * math.log2(ratio) - semitones) < 1e-9


def test_the_old_conversion_really_was_wrong():
    """Pinned so the reason is not lost: 1 + p*0.4 is not p semitones."""
    for semitones in (1.2, -0.9):
        old = 1 + semitones * 0.4
        assert abs(12 * math.log2(old) - semitones) > 3


def test_each_character_carries_the_servers_own_height():
    """The audio paths leave the character height to the server; the browser has none.

    `Delivery.pitch` deliberately omits it (the double-count trap), so the browser
    fallback multiplies in `cfg.height` — which must be the server preset's own
    pitch, or Night speaks at 0 with no key and at -2 with one.
    """
    import sys

    sys.path.insert(0, str(ROOT))
    from server import tts

    text = PANEL.read_text()
    body = text[text.index("const CHARACTERS = {"):]
    body = body[:body.index("\n  };")]
    found = {name: float(h) for name, h in re.findall(r"(\w+): \{.*?height: (-?[\d.]+)", body)}
    assert set(found) == {"night", "warm", "studio", "playful"}, found
    for name, height in found.items():
        assert height == pytest.approx(tts.preset(name).pitch), name
    line = _panel_pitch_line()
    assert "Math.pow(2, (cfg.height || 0) / 12)" in line, line
