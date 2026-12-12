"""Cartesia is paced the same from the server as from the panel.

`js/voice.js` clamps its Cartesia speed to 0.7..1.2 before sending. The server's
`cartesia_body()` sent `p.speed` as it came out of `_apply()`, which allows
0.5..1.5 — so a fast playful clause (1.06 x 1.4 = 1.48) went out 0.28 faster on
the server path than on the panel, and a slow Night clause (0.92 x 0.6 = 0.55)
fell below the 0.6 the API takes.
"""
import pathlib
import re

from server import tts

PANEL = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"


def _panel_bounds() -> tuple[float, float]:
    """The clamp on the panel's own Cartesia request, read from js/voice.js."""
    text = PANEL.read_text()
    # The Cartesia body is the one that names sonic-2.
    start = text.index("model_id: model() || 'sonic-2'")
    block = text[start:start + 800]
    m = re.search(r"speed: clamp\(shaped\.pace, ([\d.]+), ([\d.]+)\)", block)
    assert m, "the panel's Cartesia clamp moved"
    return float(m.group(1)), float(m.group(2))


def _speed(name: str, pace: float) -> float:
    return tts.cartesia_body("Theek hai.", tts.preset(name, tts.Delivery(pace=pace)))[
        "generation_config"]["speed"]


def test_a_fast_clause_is_clamped_where_the_panel_clamps_it():
    low, high = _panel_bounds()
    raw = tts.preset("playful", tts.Delivery(pace=1.4)).speed
    assert raw > high, "the fixture no longer reaches the bound"
    assert _speed("playful", 1.4) == high == 1.2


def test_a_slow_clause_is_lifted_to_the_apis_floor():
    low, _ = _panel_bounds()
    raw = tts.preset("night", tts.Delivery(pace=0.6)).speed
    assert raw < low, "the fixture no longer reaches the bound"
    assert _speed("night", 0.6) == low == 0.7


def test_an_ordinary_clause_keeps_its_own_pace():
    for name in ("night", "warm", "studio", "playful"):
        p = tts.preset(name, tts.Delivery(pace=1.0))
        assert _speed(name, 1.0) == p.speed, name
