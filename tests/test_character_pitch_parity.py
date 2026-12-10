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
