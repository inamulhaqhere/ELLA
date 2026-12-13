"""A line with no feeling of its own is said in the character's, on both sides.

`shape()` in js/voice.js takes the feeling it was given, or falls back to the
character's (`EMOTIONS[emo] || EMOTIONS.warm`), and `speak()` passes
`detectEmotion(text) || cfg.emotion`. The server had no such fallback: a preset's
`emotion` list holds MiniMax's direction word ("whisper", "calm", "happy"), and
that word was read as the feeling. So a neutral Night line was keyed "whisper"
— a name neither table knows — and got no tag, while the panel stamped
seductive's; a neutral Warm line was keyed "happy" and got happy's tag and
instruction instead of warm's.
"""
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"


def _panel_characters() -> dict[str, str]:
    text = PANEL.read_text()
    start = text.index("const CHARACTERS = {")
    body = text[start:text.index("\n  };", start)]
    return dict(re.findall(r"\n    ([a-z]+): \{[^\n]*?emotion: '([a-z]+)'", body))


def test_the_server_carries_the_panels_base_feeling():
    panel = _panel_characters()
    assert panel, "the panel's CHARACTERS table did not parse"
    assert set(panel) == set(tts.BASE_FEELING), (sorted(panel), sorted(tts.BASE_FEELING))
    for name, feeling in panel.items():
        assert tts.BASE_FEELING[name] == feeling, name


@pytest.mark.parametrize("name", ["night", "warm", "studio", "playful"])
def test_a_neutral_line_is_keyed_by_the_characters_feeling(name):
    p = tts.preset(name)
    assert tts._feeling_key(p) == tts.BASE_FEELING[name]


@pytest.mark.parametrize("alias,character", [("dawn", "studio"), ("day", "studio"),
                                            ("evening", "warm"), ("night", "night")])
def test_an_hour_name_carries_its_characters_feeling(alias, character):
    assert tts._feeling_key(tts.preset(alias)) == tts.BASE_FEELING[character]


def test_a_neutral_night_line_now_gets_seductives_tag():
    """It used to be keyed "whisper", which has no tag list, so it got none."""
    out = tts.tagged_text("Theek hai, dekhti hoon abhi.", tts.preset("night"), "eleven_v3")
    assert out.split(" ")[0] in tts.FEELING_TAGS["seductive"], out


def test_a_neutral_warm_line_takes_warms_tag_not_happys():
    out = tts.tagged_text("Theek hai, dekhti hoon abhi.", tts.preset("warm"), "eleven_v3")
    assert out.split(" ")[0] in tts.FEELING_TAGS["warm"], out
    assert out.split(" ")[0] not in tts.FEELING_TAGS["happy"]


@pytest.mark.parametrize("name", ["night", "warm", "studio", "playful"])
def test_a_detected_feeling_still_wins_over_the_base(name):
    p = tts.preset(name, tts.Delivery(emotion="tired"))
    assert tts._feeling_key(p) == "tired"


def test_every_base_feeling_has_an_instruction_and_a_direction():
    for feeling in tts.BASE_FEELING.values():
        assert feeling in tts.FEELING_INSTRUCTIONS, feeling
        assert feeling in tts.GEMINI_DIRECTIONS, feeling
