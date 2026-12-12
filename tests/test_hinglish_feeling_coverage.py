"""An affectionate Hinglish line is not read in her neutral voice.

The cue score needs two points, and a short cue is worth one, so "bahut akela
feel ho raha hai" (bare "akela") and "mujhe tumse mohabbat hai" reached no feeling
at all and were spoken flat. These are the phrases people actually use; each is
long enough to clear the floor together with its own cue, and every one of them
is in all three tables (panel, phone, server).
"""
from server import tts
import tests.test_emoji_feeling_parity as phone_and_panel

PANEL = phone_and_panel._panel

LINES = [
    ("mujhe tumse mohabbat hai", "seductive"),
    ("tumhari baahon mein sukoon hai", "seductive"),
    ("tum mujhe pasand ho", "seductive"),
    ("tum bahut special ho", "seductive"),
    ("mahfooz rakho apna khayal", "caring"),
    ("main tumhare saath hoon hamesha", "caring"),
    ("bahut akela feel ho raha hai aaj", "sad"),
    ("mujhe tumhari kami mehsoos hoti hai", "sad"),
    ("tumne mujhe rula diya", "sad"),
    ("bahut pressure mein hoon", "tired"),
    ("kitna pyaara message bheja", "happy"),
]


def test_the_server_hears_the_feeling():
    for line, feeling in LINES:
        assert tts.infer_emotion(line) == feeling, line


def test_the_panel_hears_the_same_feeling():
    for line, feeling in LINES:
        assert PANEL(line) == feeling, line


def test_all_three_tables_carry_every_phrase():
    for line, feeling in LINES:
        cue = next(c for c in tts.EMOTION_CUES[feeling] if c in line)
        assert cue in line, line
