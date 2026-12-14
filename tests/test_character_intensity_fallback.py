"""A streamed clause carries the character's intensity, as both clients send it.

`synthesize_stream()` shapes each clause from text and style alone, and `_apply()`
filled the intensity slot with the preset's *style* in that slot when the
delivery carried none — so a streamed Warm reply was shaped at 0.45 where the
panel asks for 0.62 (its `CHARACTERS.warm.intensity`), and came out a little
flatter than hers. `clause_delivery()` sets it now; a client's own value wins.
"""
import re

import pytest

from server import tts

PANEL = open("js/voice.js", encoding="utf-8").read()
PHONE = open("web/src/voice.ts", encoding="utf-8").read()


def _panel_intensities():
    rows = {}
    for name in ("night", "warm", "studio", "playful"):
        m = re.search(rf"{name}: \{{[^}}]*?intensity: ([\d.]+)", PANEL)
        assert m, f"{name} row moved in js/voice.js"
        rows[name] = float(m.group(1))
    return rows


def _phone_intensities():
    rows = {}
    for name in ("night", "warm", "studio", "playful"):
        m = re.search(rf"{name}: \{{ intensity: ([\d.]+),", PHONE)
        assert m, f"{name} row moved in web/src/voice.ts"
        rows[name] = float(m.group(1))
    return rows


def test_the_table_is_the_panels():
    assert tts.CHARACTER_INTENSITY == _panel_intensities()


def test_the_table_is_the_phones():
    assert tts.CHARACTER_INTENSITY == _phone_intensities()


@pytest.mark.parametrize("character", ["night", "warm", "studio", "playful"])
def test_a_streamed_clause_carries_the_characters_intensity(character):
    d = tts.clause_delivery("Theek hai, baat karte hain.", 1, 3, character=character)
    assert d.intensity == pytest.approx(tts.CHARACTER_INTENSITY[character])


@pytest.mark.parametrize("character", ["night", "warm", "studio", "playful"])
def test_the_streamed_clause_is_shaped_like_the_panels(character):
    """0.6 * style + 0.4 * intensity with no feeling shift, the panel's mix."""
    shaped = tts.preset(character, tts.clause_delivery("Theek hai, baat karte hain.", 1, 3,
                                                       character=character))
    p = tts.PRESETS[character]
    plain = tts.clause_delivery("Theek hai, baat karte hain.", 1, 3, character=character)
    assert shaped.style >= p.style * 0.6 + tts.CHARACTER_INTENSITY[character] * 0.4 - 1e-9
    assert plain.breath is not None


def test_a_clients_own_intensity_wins():
    d = tts.clause_delivery("Theek hai, baat karte hain.", 1, 3,
                            base=tts.Delivery(intensity=0.15), character="warm")
    assert d.intensity == pytest.approx(0.15)
