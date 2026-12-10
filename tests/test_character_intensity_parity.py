"""A character is as expressive on the phone as the panel asks her to be.

The panel's CHARACTERS carry an intensity (Night 0.7, Warm 0.62, Studio 0.4,
Playful 0.66) that the server folds into its `style` (`_apply` in server/tts.py).
The phone's table had drifted (0.55 / 0.8 / 1.0 / 1.02), so Studio asked for full
theatre where the panel asks for crisp and level — the phone's Studio came out as
played as her Playful.
"""
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

CHARACTERS = ["night", "warm", "studio", "playful"]


def _panel() -> dict:
    body = PANEL[PANEL.index("const CHARACTERS = {"):]
    body = body[:body.index("\n  };")]
    return {k: float(v) for k, v in re.findall(r"(\w+): \{[^}]*?intensity: ([\d.]+),", body)}


def _phone() -> dict:
    body = PHONE[PHONE.index("const CHARACTER_DELIVERY"):]
    body = body[:body.index("\n};")]
    return {k: float(v) for k, v in re.findall(r"(\w+): \{[^}]*?intensity: ([\d.]+),", body)}


@pytest.mark.parametrize("character", CHARACTERS)
def test_the_phone_is_as_expressive_as_the_panel(character):
    assert _phone()[character] == pytest.approx(_panel()[character])


def test_studio_is_the_least_theatrical():
    phone = _phone()
    assert phone["studio"] < min(phone["night"], phone["warm"], phone["playful"])


def test_all_four_were_read():
    """A parse that silently found nothing would pass the loops above."""
    assert sorted(_phone()) == sorted(CHARACTERS)
