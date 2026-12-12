"""Azure is sent a change of pace, not a multiplier.

`speed` is a multiplier everywhere in this codebase (0.92 is a shade slower),
and the SSML asked for `rate="{speed:+.0%}"` — so the same 0.92 went out as
"+92%", which Azure reads as 92% *faster*. A slow character spoke nearly twice
as fast on Azure as on every other provider.
"""
from server import tts


def test_a_slow_character_is_a_minus_on_azure():
    night = tts.preset("night")
    ssml = tts.azure_ssml("Ek baat kehni hai", night)
    assert f'rate="{(night.speed - 1.0) * 100:+.0f}%"' in ssml
    assert 'rate="-8%"' in ssml
    assert 'rate="+92%"' not in ssml


def test_a_quick_character_is_a_small_plus_on_azure():
    assert 'rate="+6%"' in tts.azure_ssml("Chalo", tts.preset("playful"))
    assert 'rate="+0%"' in tts.azure_ssml("Theek", tts.preset("studio"))


def test_the_pitch_is_semitones_and_the_text_is_escaped():
    ssml = tts.azure_ssml("A & B <theek>", tts.preset("night"))
    assert 'pitch="-2st"' in ssml
    assert "A &amp; B &lt;theek&gt;" in ssml
