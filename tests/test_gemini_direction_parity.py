"""The panel steers Gemini by the feeling, in the server's own words.

Gemini TTS takes no style field, so the sentence at the front of the prompt is
the whole steer. server/tts.py has GEMINI_DIRECTIONS ("seductive: in a low,
breathy, intimate voice, close to the microphone"); the panel sent only the
character's generic sentence, so a seductive line on the panel's own Google key
was told to sound "close, easy, a little smiling" where the server says "low,
breathy, intimate". Both tables and the built sentence are checked here.
"""
import json
import pathlib
import re
import subprocess

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()

FEELINGS = sorted(tts.EMOTION_MAP)


def _panel_directions() -> dict:
    body = PANEL[PANEL.index("const GEMINI_DIRECTIONS = {"):]
    body = body[:body.index("\n  };")]
    return dict(re.findall(r"(\w+): '([^']+)'", body))


def _direction(emotion: str, humanise: bool = True) -> str:
    start = PANEL.index("function geminiDirection(")
    i, depth = PANEL.index("{", start), 0
    while i < len(PANEL):
        depth += {"{": 1, "}": -1}.get(PANEL[i], 0)
        i += 1
        if depth == 0:
            break
    table = PANEL[PANEL.index("const GEMINI_DIRECTIONS = {"):]
    table = table[:table.index("\n  };")] + "\n  };"
    shaped = {"emotion": emotion, "pace": 1, "pitch": 0, "breath": 0.2,
              "profile": {"instructions": "Warm, low and unhurried."}}
    script = (table + "\n" + PANEL[start:i] + "\n"
              + "console.log(JSON.stringify(geminiDirection(" + json.dumps(shaped)
              + ", " + json.dumps({"humanise": humanise}) + ")));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("feeling", FEELINGS)
def test_the_panel_uses_the_server_words(feeling):
    assert _panel_directions()[feeling] == tts.GEMINI_DIRECTIONS[feeling]


@pytest.mark.parametrize("feeling", ["seductive", "tired", "annoyed"])
def test_the_feeling_reaches_the_prompt(feeling):
    said = _direction(feeling)
    assert tts.GEMINI_DIRECTIONS[feeling] in said, said


def test_the_character_still_reaches_the_prompt():
    said = _direction("warm")
    assert "warm, low and unhurried" in said.lower(), said


def _direction_full(emotion: str, cfg: dict) -> str:
    start = PANEL.index("function geminiDirection(")
    i, depth = PANEL.index("{", start), 0
    while i < len(PANEL):
        depth += {"{": 1, "}": -1}.get(PANEL[i], 0)
        i += 1
        if depth == 0:
            break
    table = PANEL[PANEL.index("const GEMINI_DIRECTIONS = {"):]
    table = table[:table.index("\n  };")] + "\n  };"
    shaped = {"emotion": emotion, "pace": 1, "pitch": -2.2, "breath": 0.2,
              "profile": {"instructions": "Warm, low and unhurried.", "pitch": -2}}
    script = (table + "\n" + PANEL[start:i] + "\n"
              + "console.log(JSON.stringify(geminiDirection(" + json.dumps(shaped)
              + ", " + json.dumps(cfg) + ")));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_lift_tests_the_swing_not_the_height():
    """Night sits at -2: her base height must not read as a settle.

    The server tests `clause_pitch`, the clause's own swing, and never the
    character's base pitch (`gemini_direction` in server/tts.py). The panel read
    the whole `shaped.pitch`, so a Night clause with no swing of its own was
    told to "settle" here and nowhere else.
    """
    night = {"humanise": True, "pitch": -4}
    said = _direction_full("warm", night)
    assert "settling at the end" not in said, said
    server = tts.preset("night", tts.Delivery(pitch=0), "theek hai")
    assert "settling at the end" not in tts.gemini_direction(server)
