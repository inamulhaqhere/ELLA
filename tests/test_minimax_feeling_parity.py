"""The panel sends MiniMax the emotion the server would have sent.

Two things must agree for a feeling to sound the same whichever half speaks:
`FEELING_MINIMAX` in js/voice.js mirrors `EMOTION_MAP` in server/tts.py, and the
panel's normalisation (`'neutral' -> 'calm'`, and `'whisper' -> 'calm'` on a model
that cannot whisper) does what `minimax_emotion()` does with the same input. Only
the server half was guarded; these check the panel half against it.
"""
import pathlib
import re

from server import tts

PANEL = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"


def _panel() -> str:
    return PANEL.read_text()


def _feeling_table() -> dict[str, str]:
    text = _panel()
    start = text.index("const FEELING_MINIMAX = {")
    body = text[start:text.index("};", start)]
    return dict(re.findall(r"([a-z]+): '([a-z]+)'", body))


def test_the_feeling_table_mirrors_the_servers_map():
    panel = _feeling_table()
    assert sorted(panel) == sorted(tts.EMOTION_MAP)
    for feeling, row in tts.EMOTION_MAP.items():
        assert panel[feeling] == row["minimax"], feeling


def test_the_panel_normalises_like_minimax_emotion():
    text = _panel()
    assert "wanted === 'neutral' ? 'calm'" in text
    assert "wanted === 'whisper' && !whisperOk ? nextMini : wanted" in text
    # The server's own answer for the same inputs: a whisper feeling on a model
    # that cannot whisper falls to the character's own name next (calm on Night,
    # happy on Warm), and stays a whisper on a model that can.
    whispery = tts._apply(tts.preset("night"), tts.Delivery(emotion="seductive"))
    assert tts.minimax_emotion(whispery, "speech-02-hd") == "calm"
    assert tts.minimax_emotion(whispery, "speech-2.8-hd") == "whisper"
    warm_sed = tts._apply(tts.preset("warm"), tts.Delivery(emotion="seductive"))
    assert tts.minimax_emotion(warm_sed, "speech-02-hd") == "happy"
    # A level feeling is calm on both, and the panel's 'neutral' maps to it too.
    level = tts._apply(tts.preset("studio"), tts.Delivery(emotion="focused"))
    assert tts.minimax_emotion(level, "speech-02-hd") == "calm"
