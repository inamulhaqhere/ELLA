"""Cartesia hears the feeling the panel steers it with.

`EMOTIONS[feeling].cartesia` in js/voice.js is the emotion steering the panel sends
(sad -> ["sadness", "calm"], urgent -> ["surprise", "anger"]). The server's
`_cartesia()` sent only speed and volume, so a sad line came back emotionally
neutral from the server while the same line was steered on the panel. The table now
lives in `server/tts.py` and `cartesia_body()` puts it in the request.
"""
import pathlib
import re

from server import tts

PANEL = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"


def _panel_table() -> dict[str, list[str]]:
    text = PANEL.read_text()
    start = text.index("const EMOTIONS = {")
    body = text[start:text.index("\n  };", start)]
    rows = {}
    for m in re.finditer(r"\n    ([a-z]+): \{(.*?)\n    \}", body, re.S):
        c = re.search(r"cartesia: \[([^\]]*)\]", m.group(2))
        if c:
            rows[m.group(1)] = [w.strip().strip("'") for w in c.group(1).split(",") if w.strip()]
    return rows


def test_the_server_carries_the_panels_steering():
    panel = _panel_table()
    assert len(panel) == 12
    for feeling, words in panel.items():
        assert list(tts.EMOTION_CARTESIA[feeling]) == words, feeling


def test_the_body_carries_the_feelings_emotions():
    sad = tts.preset("warm", tts.Delivery(emotion="sad"))
    body = tts.cartesia_body("Aaj mann nahi lag raha.", sad)
    assert body["__experimental_controls"]["emotion"] == ["sadness", "calm"]
    # The rest of the request is untouched.
    assert body["transcript"] == "Aaj mann nahi lag raha."
    assert body["generation_config"]["speed"] == sad.speed


def test_a_line_with_no_feeling_sends_no_steering():
    plain = tts.preset("warm", tts.Delivery(emotion=""))
    assert "__experimental_controls" not in tts.cartesia_body("Theek hai.", plain)


def test_the_panel_puts_it_where_cartesia_reads_it():
    """Top-level `emotion` is ignored by Cartesia; the panel now uses the
    server's `__experimental_controls` field."""
    text = PANEL.read_text()
    assert "body.__experimental_controls = { emotion: shaped.profile.cartesia };" in text
    assert "emotion: shaped.profile.cartesia," not in text
