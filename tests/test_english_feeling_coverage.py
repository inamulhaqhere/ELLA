"""An English affectionate or hurt line is not read in her neutral voice.

The cue tables were rich in Hinglish and thin in English: "I really like you",
"you look beautiful", "I miss us", "I feel so alone", "it hurts so much" and
"I'm here for you" all scored zero and were spoken flat. These are the phrases
the same feelings are said in when the reply is in English; each clears the
two-point floor alone, and all three layers carry them.
"""
import tests.test_emoji_feeling_parity as layers
from server import tts

PANEL, PHONE = layers._panel, layers._phone

LINES = [
    ("I really like you", "seductive"),
    ("you look beautiful", "seductive"),
    ("I miss us", "seductive"),
    ("hold me for a minute", "seductive"),
    ("I feel so alone", "sad"),
    ("nobody cares", "sad"),
    ("that really hurt", "sad"),
    ("it hurts so much", "sad"),
    ("I'm done with this", "sad"),
    ("I'm here for you", "caring"),
    ("get some rest", "caring"),
    ("I'm worried about you", "caring"),
]


def test_every_layer_hears_the_feeling():
    for line, feeling in LINES:
        assert (PANEL(line), PHONE(line), tts.infer_emotion(line)) == (feeling,) * 3, line


def test_the_server_table_carries_each_phrase():
    for line, feeling in LINES:
        assert any(cue in line.lower() for cue in tts.EMOTION_CUES[feeling]), line


def test_work_talk_is_still_not_romantic():
    for line in ("deploy is done", "build passed", "commit pushed"):
        assert tts.infer_emotion(line) in ("", "focused", "happy", "excited"), line
