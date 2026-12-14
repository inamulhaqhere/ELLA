"""A neutral clause borrows the reply's feeling before the character's.

The panel shapes each clause with `detectEmotion(clause) || overall`. The server
had `d.emotion or infer_emotion(text) or BASE_FEELING[character]`, so a clause
with no cue of its own fell straight to the character's mood: in a happy answer
at Night every plain clause kept seductive's breath (0.72) and pace instead of
happy's, where the panel and the phone lean it in (breath about 0.45) and quicken
it (pace about 1.04). `clause_delivery(overall=...)` supplies the reply's feeling
and `synthesize_stream()` reads it from the whole reply.
"""
import asyncio

import pytest

from server import tts

PLAIN = "Theek hai, baat karte hain."


def test_the_reply_feeling_stands_in_for_a_neutral_clause():
    by_reply = tts.clause_delivery(PLAIN, 1, 3, character="night", overall="happy")
    by_sent = tts.clause_delivery(PLAIN, 1, 3,
                                  base=tts.Delivery(emotion="happy"), character="night")
    assert by_reply.breath == pytest.approx(by_sent.breath, abs=1e-9)
    assert by_reply.pace == pytest.approx(by_sent.pace, abs=1e-9)


def test_a_happy_reply_leans_a_plain_clause_in():
    """The audible difference: the breath factor drops off the character's 1.0."""
    character_only = tts.clause_delivery(PLAIN, 1, 3, character="night")
    happy = tts.clause_delivery(PLAIN, 1, 3, character="night", overall="happy")
    assert character_only.breath > 0.9
    assert happy.breath < 0.6
    assert happy.pace > character_only.pace


def test_the_clauses_own_feeling_still_wins():
    said = tts.clause_delivery("Bohot bura hua yaar.", 1, 3, character="night", overall="happy")
    plain = tts.clause_delivery("Bohot bura hua yaar.", 1, 3, character="night")
    assert said.breath == pytest.approx(plain.breath, abs=1e-9)
    assert said.pace == pytest.approx(plain.pace, abs=1e-9)


def test_the_stream_sends_the_replys_feeling_to_every_clause(monkeypatch):
    seen = []

    async def fake_synthesize(spoken, style, delivery=None, ctx=None, prefer=""):
        seen.append(delivery)
        return b"\x00", "fake"

    monkeypatch.setattr(tts, "synthesize", fake_synthesize)
    reply = "Bohot khushi hui tumse mil kar! Theek hai, baat karte hain."

    async def run():
        frames = []
        async for frame in tts.synthesize_stream(reply, "night"):
            frames.append(frame)
        return frames

    frames = asyncio.run(run())
    assert frames
    plain = [d for d, f in zip(seen, frames) if d is not None and f.get("clause") == PLAIN]
    assert plain, "the plain clause was not streamed"
    alone = tts.clause_delivery(PLAIN, 1, len(seen), character="night",
                                overall=tts.infer_emotion(reply))
    assert plain[0].breath == pytest.approx(alone.breath, abs=1e-6)
