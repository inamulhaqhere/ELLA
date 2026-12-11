"""A feeling is as loud on the server as it is in the browser.

`EMOTION_GAIN` in js/voice.js and web/src/voice.ts gives each feeling its own level
(seductive 0.72, sad 0.8, urgent 1.08). The server's `_apply()` never touched
volume, so every provider call went at the preset's 1.0 and a sad line was as loud
from MiniMax as a happy one, while the same line in the browser voice came out at
0.8. The table now lives in `server/tts.py` too, and MiniMax (the provider that
takes a `vol`) is sent the scaled value. ElevenLabs has no volume parameter at all,
so nothing is claimed for it.
"""
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"
PHONE = ROOT / "web" / "src" / "voice.ts"


def _js_table(path: pathlib.Path) -> dict[str, float]:
    text = path.read_text()
    start = text.index("EMOTION_GAIN")
    start = text.index("{", start)
    body = text[start:text.index("};", start)]
    rows = {}
    for m in re.finditer(r"([a-z]+): ([0-9.]+)", body):
        rows[m.group(1)] = float(m.group(2))
    return rows


def test_the_server_carries_the_same_table():
    assert tts.EMOTION_GAIN == _js_table(PANEL)
    assert tts.EMOTION_GAIN == _js_table(PHONE)


def test_a_sad_line_is_quieter_than_a_happy_one():
    assert tts.EMOTION_GAIN["sad"] < tts.EMOTION_GAIN["happy"]
    assert tts.EMOTION_GAIN["seductive"] < 0.8


def test_minimax_is_sent_the_feeling_s_level():
    sad = tts.preset("warm", tts.Delivery(emotion="sad"))
    happy = tts.preset("warm", tts.Delivery(emotion="happy"))
    assert sad.volume == pytest.approx(1.0)
    assert round(sad.volume * tts.EMOTION_GAIN.get(sad.said, 1.0), 3) == 0.8
    assert round(happy.volume * tts.EMOTION_GAIN.get(happy.said, 1.0), 3) == 1.02
