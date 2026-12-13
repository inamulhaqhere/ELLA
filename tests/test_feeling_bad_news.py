"""Bad news is not read as good news, and a sad line is not read as neutral.

"kuch bura ho gaya" scored only the generic excited "ho gaya" (2 points) and came
out cheerful on all three layers; "main udas hoon" scored one, because only the
bare "udaas" was a cue, and landed on her neutral voice. The phrase that names
the feeling now outranks the generic one, exactly as the fed-up phrases already do.
"""
import tests.test_emoji_feeling_parity as layers
from server import tts

PANEL, PHONE = layers._panel, layers._phone


def _all(line: str) -> tuple[str, str, str]:
    return (PANEL(line) or "-", PHONE(line) or "-", tts.infer_emotion(line) or "-")


def test_bad_news_is_sad_not_cheerful():
    for line in ("kuch bura ho gaya", "bura ho gaya yaar"):
        assert _all(line) == ("sad", "sad", "sad"), _all(line)


def test_a_plain_sad_line_reaches_sad():
    for line in ("main udas hoon aaj", "bohot udaas hoon", "main udas hoon"):
        assert _all(line) == ("sad", "sad", "sad"), _all(line)


def test_good_news_is_still_cheerful():
    for line in ("ho gaya!", "kaam ho gaya", "sab theek ho gaya"):
        assert "sad" not in _all(line)[2], line
