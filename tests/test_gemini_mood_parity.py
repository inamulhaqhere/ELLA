"""Gemini hears the feeling's whole sentence from the server too.

The panel's `geminiDirection` pushes two things per feeling: the short
`GEMINI_DIRECTIONS` phrase and the feeling's full `EMOTIONS[f].instructions`
sentence ("intimate and slow, close to the microphone..."). The server sent only
the short phrase, so a seductive line spoken through the server's Google key lost
the half that makes it sound like the feeling rather than a label.
"""
import dataclasses
import pathlib
import re

from server import tts

PANEL = (pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()


def _panel_moods() -> dict:
    start = PANEL.index("const EMOTIONS = {")
    block = PANEL[start:PANEL.index("\n  };", start)]
    out, cur = {}, None
    for line in block.split("\n"):
        m = re.match(r"\s{4}(\w+): \{", line)
        if m:
            cur = m.group(1)
        m = re.search(r"instructions: '(.*)',\s*$", line)
        if m and cur:
            out[cur] = m.group(1)
    return out


def test_every_feeling_carries_the_panels_own_sentence():
    panel = _panel_moods()
    assert len(panel) == 12
    for feeling, sentence in panel.items():
        assert tts.EMOTION_MOODS[feeling] == sentence, feeling


def _said(feeling: str, **d) -> str:
    return tts.gemini_direction(tts.preset("warm", tts.Delivery(emotion=feeling, **d)))


def test_the_mood_follows_the_short_direction():
    text = _said("seductive", pace=0.9)
    short = tts.GEMINI_DIRECTIONS["seductive"]
    mood = tts.EMOTION_MOODS["seductive"].rstrip(".").lower()
    assert text.index(short) < text.index(mood[:40]), text
    assert mood[:40] in text


def test_the_whole_sentence_keeps_its_capitals_after_the_first_word():
    text = _said("warm")
    assert "warm, low and unhurried. Speak like someone" in text


def test_the_mood_is_gated_like_humanise():
    quiet = dataclasses.replace(tts.preset("warm", tts.Delivery(emotion="warm")),
                                softening=0.0)
    assert "Speak like someone" not in tts.gemini_direction(quiet)
