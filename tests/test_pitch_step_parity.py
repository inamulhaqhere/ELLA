"""The rule for a clause's pitch on the whole-semitone providers.

Two things are deliberate here, and both are easy to "fix" wrongly: a clause that
carries a shaped pitch is taken as shaped — the tiny contour and drift under half
a semitone must reach the provider as no change of note, or two plain clauses drift
apart in height instead of in tempo (tests/test_phase_ef.py guards that) — while a
clause that carries no pitch at all gets the feeling's own whole semitone from
`EMOTION_STEP`. The pitch is also clamped to what every provider accepts.
"""
from server import tts


def _pitch(emotion: str, shaped: float | None) -> int:
    d = tts.Delivery(emotion=emotion, pitch=shaped)
    return tts._apply(tts.preset("warm"), d).pitch


def test_a_shaped_pitch_is_taken_as_shaped():
    assert _pitch("excited", 2.4) == 2
    assert _pitch("sad", -1.7) == -2
    assert _pitch("warm", 3.0) == 3


def test_a_contour_under_half_a_semitone_is_not_a_note():
    assert _pitch("sad", -0.08) == 0
    assert _pitch("happy", 0.07) == 0
    assert _pitch("annoyed", -0.42) == 0


def test_a_clause_with_no_pitch_gets_the_feelings_step():
    assert _pitch("sad", None) == -1
    assert _pitch("happy", None) == 1
    assert _pitch("warm", None) == 0


def test_an_explicit_zero_pitch_is_not_the_same_as_no_pitch():
    assert _pitch("sad", 0.0) == -1


def test_the_pitch_never_leaves_the_providers_range():
    assert tts._apply(tts.preset("playful"), tts.Delivery(emotion="sad", pitch=-40)).pitch == -12
    assert tts._apply(tts.preset("playful"), tts.Delivery(emotion="happy", pitch=40)).pitch == 12
