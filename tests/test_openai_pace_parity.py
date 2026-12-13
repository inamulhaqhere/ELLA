"""OpenAI hears the clause's pace and the breath rule from the server too.

The panel's own OpenAI call writes the shaped numbers into the instruction
(`Pace 0.92x, pitch -2.00`) and, with humanise on, asks for breaths at the
commas (`js/voice.js`, the `provider === 'openai'` branch). The server's
`_openai` sent only the feeling's words, so a clause the client quickened or
slowed reached the steerable model with no pace at all. `openai_instructions()`
now appends the same numbers, gated on the preset's softening (what the
humanise toggle feeds).
"""
import dataclasses

from server import tts


def test_the_numbers_reach_the_instruction():
    p = tts._apply(tts.preset("playful"), tts.Delivery(pace=1.3, breath=0.2))
    text = tts.openai_instructions(p, "playfully, with a smile you can hear")
    assert f"Pace {p.speed:.2f}x" in text and "Pace 1.00x" not in text
    assert f"pitch {'+' if p.clause_pitch > 0 else ''}{p.clause_pitch:.2f}" in text
    assert text.startswith(tts.FEELING_INSTRUCTIONS[tts._feeling_key(p)])
    assert "Delivery:" not in text


def test_a_slowed_clause_tells_the_model_so():
    d = tts.Delivery(pace=0.7)
    p = tts._apply(tts.preset("night"), d)
    assert p.speed < tts.preset("night").speed
    assert f"Pace {p.speed:.2f}x" in tts.openai_instructions(p)


def test_a_softened_clause_asks_for_the_breaths():
    soft = dataclasses.replace(tts.preset("night"), softening=0.62)
    hard = dataclasses.replace(soft, softening=0.0)
    assert "breaths at commas" in tts.openai_instructions(soft)
    assert "breaths at commas" not in tts.openai_instructions(hard)


def test_openai_uses_the_helper():
    import inspect
    src = inspect.getsource(tts._openai)
    assert "openai_instructions(p, feeling)" in src
