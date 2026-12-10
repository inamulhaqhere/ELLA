"""A character keeps her pace whichever half of her speaks.

The server's four presets and the phone's CHARACTER_DELIVERY both carry Night
0.92, Warm 0.97, Studio 1.00, Playful 1.06. The panel's CHARACTERS had drifted to
0.9 / 0.97 / 1.02 / 1.05, and the panel's browser voice multiplies by its own
number while the server path divides it out and applies the preset's — so the
same character drew slightly different tempi on the desktop and through the
server, and Night was the slowest of the three.
"""
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

CHARACTERS = ["night", "warm", "studio", "playful"]


def _panel_paces() -> dict:
    body = PANEL[PANEL.index("const CHARACTERS = {"):]
    body = body[:body.index("\n  };")]
    return {k: float(v) for k, v in re.findall(r"(\w+): \{[^}]*?pace: ([\d.]+),", body)}


def _phone_paces() -> dict:
    body = PHONE[PHONE.index("const CHARACTER_DELIVERY"):]
    body = body[:body.index("\n};")]
    return {k: float(v) for k, v in re.findall(r"(\w+): \{[^}]*?pace: ([\d.]+)", body)}


def _server_paces() -> dict:
    return {name: p.speed for name, p in tts.PRESETS.items()}


@pytest.mark.parametrize("character", CHARACTERS)
def test_the_panel_draws_the_server_pace(character):
    assert _panel_paces()[character] == pytest.approx(_server_paces()[character])


@pytest.mark.parametrize("character", CHARACTERS)
def test_the_phone_draws_the_server_pace(character):
    assert _phone_paces()[character] == pytest.approx(_server_paces()[character])


def test_all_four_characters_were_read():
    """A parse that silently found nothing would pass the loops above."""
    assert sorted(_panel_paces()) == sorted(CHARACTERS)
    assert sorted(_phone_paces()) == sorted(CHARACTERS)
