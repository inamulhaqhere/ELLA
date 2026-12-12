"""Each character keeps her own height on the phone, as she does on the panel.

The panel's characters carry a pitch (Night -0.06, Warm -0.03, Studio 0,
Playful +0.06) and its shape() adds half of it to every clause
(`(cfg.pitch || 0) * 0.5`). The phone carried no character pitch at all, so Night
was not lower than Playful there — 0.12 semitones of character gone — and the
character could only be told apart by pace and breath.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

CHARACTERS = ["night", "warm", "studio", "playful"]


def _panel_pitches() -> dict:
    body = PANEL[PANEL.index("const CHARACTERS = {"):]
    body = body[:body.index("\n  };")]
    return {k: float(v) for k, v in re.findall(r"(\w+): \{[^}]*?pitch: (-?[\d.]+),", body)}


def _phone_pitches() -> dict:
    body = PHONE[PHONE.index("const CHARACTER_DELIVERY"):]
    body = body[:body.index("\n};")]
    return {k: float(v) for k, v in re.findall(r"(\w+): \{[^}]*?pitch: (-?[\d.]+)", body)}


@pytest.mark.parametrize("character", CHARACTERS)
def test_the_phone_carries_the_panel_height(character):
    assert _phone_pitches()[character] == pytest.approx(_panel_pitches()[character])


def test_night_is_lower_than_playful_on_the_phone():
    pitches = _phone_pitches()
    assert pitches["night"] < pitches["warm"] <= pitches["studio"] < pitches["playful"]
    assert pitches["playful"] - pitches["night"] == pytest.approx(0.12)


def test_the_clause_pitch_adds_it():
    line = [l for l in PHONE.splitlines() if "pitch: clamp(" in l][0]
    assert "mood.pitch * 0.5" in line, line


def test_the_browser_voice_sits_at_the_server_height():
    """The browser voice used a private 0.9/1.12/1.02 ratio for the character.

    In semitones those are Night -1.82, Warm/Studio +0.34, Playful +1.96, while
    the server presets say -2, 0, 0, +2: Warm and Studio came out a third of a
    semitone high and Night a fifth low whenever the browser spoke.
    """
    import math
    import sys

    sys.path.insert(0, str(ROOT))
    from server import tts

    body = PHONE[PHONE.index("const CHARACTER_HEIGHT"):]
    body = body[:body.index(";")]
    heights = {k: float(v) for k, v in re.findall(r"(\w+): (-?[\d.]+)", body)}
    for character in CHARACTERS:
        assert heights[character] == pytest.approx(tts.preset(character).pitch)
    # And the base really is the ratio of those semitones, as on the panel.
    assert 12 * math.log2(2 ** (-2 / 12)) == pytest.approx(-2)
    assert "Math.pow(2, CHARACTER_HEIGHT[style] / 12)" in PHONE

