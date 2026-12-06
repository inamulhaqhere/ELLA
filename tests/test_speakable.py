"""A voice says the words, not the formatting.

The panel cleans its own text (js/voice.js spokenText) before asking for audio,
but the HUD and any other caller post raw chat text to /api/tts. Without the
same cleaning the chosen model reads "**Done**", `backticks` and emoji aloud.
"""
import base64
import asyncio

import pytest

from server import tts


def run(coro):
    return asyncio.run(coro)


def test_markdown_and_emoji_are_not_spoken():
    out = tts.speakable("**Done** — `index.js` is fixed 🎉")
    assert out == "Done — index dot js is fixed"


def test_headings_bullets_and_links_flatten():
    out = tts.speakable("## Steps\n- open the file\n- run https://example.com/build")
    assert "#" not in out and "-" not in out
    assert "open the file" in out
    assert "https" not in out and "a link" in out


def test_sound_tags_survive_cleaning():
    out = tts.speakable("Add [softly] this, mix_up the two")
    assert "[softly]" in out
    assert "mix up the two" in out


def test_cleaning_is_idempotent():
    once = tts.speakable("**40%** & rising → good 🎉")
    assert tts.speakable(once) == once


def test_urdu_and_devanagari_words_are_left_alone():
    text = "سب ٹھیک ہے۔ آپ کا کام ہو گیا"
    assert tts.speakable(text) == text


def test_no_space_before_punctuation_after_emoji():
    assert tts.speakable("fixed 🎉.") == "fixed."
    assert tts.speakable("ready 👍, chalte hain") == "ready, chalte hain"


def test_synthesize_speaks_the_cleaned_line(monkeypatch):
    seen = {}

    async def fake(client, text, p, ctx):
        seen["text"] = text
        return b"\xff\xfb" + b"x" * 600

    monkeypatch.setenv("ELLA_ELEVEN_KEY", "k")
    monkeypatch.setattr(tts, "_BY_NAME", {"elevenlabs": fake})
    monkeypatch.setattr(tts, "_chain_names", lambda: ["elevenlabs"])
    monkeypatch.setattr(tts, "_cache_get", lambda key: None)
    monkeypatch.setattr(tts, "_disk_get", lambda key: None)
    monkeypatch.setattr(tts, "_cache_put", lambda key, val: None)
    monkeypatch.setattr(tts, "_disk_put", lambda key, audio, name: None)

    run(tts.synthesize("**Hi** there 🎉", "night"))
    assert seen["text"] == "Hi there"


def test_stream_hands_each_clause_cleaned(monkeypatch):
    seen = []

    async def fake_synth(piece, style, delivery=None, context=None, prefer=""):
        seen.append(piece)
        return b"\xff\xfb", "minimax"

    monkeypatch.setattr(tts, "synthesize", fake_synth)

    async def go():
        return [item async for item in tts.synthesize_stream("**Ek** hai 🎉. Do baat.", "night")]

    items = run(go())
    assert items and all("**" not in it["clause"] and "🎉" not in it["clause"] for it in items)
    assert base64.b64decode(items[0]["audio"]).startswith(b"\xff\xfb")
