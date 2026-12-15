"""A feeling reaches OpenAI's steer on the server, not only Gemini's.

`_openai` told the steerable model "breathy, intimate" or "calm, clear" by one
style threshold, so a sad and a seductive line were instructed identically while
Gemini got each feeling's own words. Both paths read GEMINI_DIRECTIONS through
`feeling_direction()` now, and every feeling maps to a different sentence.
"""
import dataclasses
import inspect

import pytest

from server import tts

FEELINGS = sorted(tts.EMOTION_MAP)


def _preset(feeling: str) -> "tts.Preset":
    return dataclasses.replace(tts.PRESETS["warm"], emotion=[feeling])


def test_every_feeling_has_its_own_words():
    directions = {f: tts.feeling_direction(_preset(f)) for f in FEELINGS}
    assert all(directions.values()), sorted(f for f, d in directions.items() if not d)
    assert len(set(directions.values())) == len(FEELINGS), "two feelings share one sentence"


def test_a_seductive_line_gets_the_intimate_words():
    assert "intimate" in tts.feeling_direction(_preset("seductive"))


def test_a_sad_line_is_not_told_the_seductive_thing():
    sad = tts.feeling_direction(_preset("sad"))
    assert "sadly" in sad and "intimate" not in sad


def test_openai_uses_the_feeling():
    """The steer must come from the feeling, not from a style threshold alone."""
    src = inspect.getsource(tts._openai)
    assert "feeling_direction(p)" in src
    assert "f\"Delivery: {feeling}.\"" in (
        src + inspect.getsource(tts.openai_instructions))


def test_the_helper_is_the_one_gemini_uses():
    """`gemini_direction` reaches GEMINI_DIRECTIONS through the shared lookup.

    It reads `_feeling_key(p)` (the detected feeling, else the character's own
    base — what the panel falls back to), then takes that key's words from
    `GEMINI_DIRECTIONS`, the same table `feeling_direction()` reads. The two
    differ only in the fallback: a spoken direction must not reach the
    character's provider word, a prompt steer must reach its base.
    """
    src = inspect.getsource(tts.gemini_direction)
    assert "_feeling_key(p)" in src
    assert "GEMINI_DIRECTIONS.get" in src
    assert "_spoken_feeling" not in src
