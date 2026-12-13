"""The server steers OpenAI with the panel's own per-feeling sentence.

The panel's direct call (`js/voice.js`, `EMOTIONS[*].instructions`) hands the
steerable model a full direction: "Intimate and slow, close to the microphone.
Breathy consonants, long vowels..." for a seductive line. `openai_instructions()`
on the server built a generic "close, warm female assistant" sentence instead,
so the default path steered the same model far more thinly than the panel did.
FEELING_INSTRUCTIONS now carries the panel's words; this pins all three.
"""
import dataclasses
import pathlib
import re

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()


def _panel_instructions() -> dict:
    body = PANEL[PANEL.index("const EMOTIONS = {"):]
    body = body[:body.index("\n  };")]
    return dict(re.findall(r"(\w+):\s*\{[^}]*?instructions:\s*'([^']*)'", body, re.S))


def _preset(feeling: str = "") -> "tts.Preset":
    # `base` is the character's own feeling; these presets state one through
    # `emotion`, so Warm's is cleared or it would win over the given feeling.
    return dataclasses.replace(tts.PRESETS["warm"], emotion=[feeling] if feeling else [], base="")


def test_every_panel_feeling_has_the_same_sentence():
    panel = _panel_instructions()
    assert len(panel) == 12, sorted(panel)
    assert sorted(panel) == sorted(tts.FEELING_INSTRUCTIONS)
    for feeling, sentence in panel.items():
        assert tts.FEELING_INSTRUCTIONS[feeling] == sentence, feeling


def test_the_server_sends_the_feeling_sentence():
    seductive = tts.openai_instructions(_preset("seductive"))
    assert seductive.startswith(tts.FEELING_INSTRUCTIONS["seductive"])
    assert "delivery:" not in seductive.lower()
    assert "Pace " in seductive


def test_no_feeling_speaks_warm_like_the_panel():
    assert tts.openai_instructions(_preset()).startswith(tts.FEELING_INSTRUCTIONS["warm"])


def test_a_feeling_the_panel_lacks_keeps_the_delivery_phrase():
    text = tts.openai_instructions(
        _preset("curious"), tts.feeling_direction(_preset("curious")))
    assert text.startswith("Speak as a close, warm female assistant.")
    assert "Delivery: " in text
