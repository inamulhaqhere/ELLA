"""A feeling the server infers carries its own tempo and breath.

`synthesize()` reads the feeling out of the line (`infer_emotion`), but the
server had no copy of the panel's `EMOTIONS[*].pace` / `EMOTIONS[*].breath`, so
a caller that shaped nothing — a bare `/api/tts`, a script — heard the
character's flat tempo and no breath, while the panel heard "tired" at 0.86 and
its own 0.75 breath. EMOTION_PACE / EMOTION_BREATH are the panel's numbers;
this pins the tables and the rule that a shaped client is left alone.
"""
import dataclasses
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()


def _panel_numbers() -> dict:
    body = PANEL[PANEL.index("const EMOTIONS = {"):]
    body = body[:body.index("\n  };")]
    starts = list(re.finditer(r"\n    (\w+): \{", body))
    out = {}
    for i, match in enumerate(starts):
        block = body[match.end():starts[i + 1].start() if i + 1 < len(starts) else len(body)]
        out[match.group(1)] = (
            float(re.search(r"pace:\s*([\d.]+)", block).group(1)),
            float(re.search(r"breath:\s*([\d.]+)", block).group(1)),
        )
    return out


def test_the_tables_are_the_panels_numbers():
    panel = _panel_numbers()
    assert len(panel) == 12, sorted(panel)
    assert sorted(panel) == sorted(tts.EMOTION_PACE) == sorted(tts.EMOTION_BREATH)
    for feeling, (pace, breath) in panel.items():
        assert tts.EMOTION_PACE[feeling] == pytest.approx(pace), feeling
        assert tts.EMOTION_BREATH[feeling] == pytest.approx(breath), feeling


def test_an_unshaped_caller_gets_the_feelings_tempo():
    base = tts.preset("night")
    tired = tts.preset("night", tts.Delivery(), "bahut thak gaya hoon")
    assert tired.said == "tired"
    assert tired.speed == pytest.approx(base.speed * tts.EMOTION_PACE["tired"])
    assert tired.softening > base.softening


def test_a_shaped_client_keeps_its_own_numbers():
    shaped = dataclasses.replace(
        tts.preset("night", tts.Delivery(pace=0.8, breath=0.5), "bahut thak gaya hoon"))
    base = tts.preset("night")
    assert shaped.speed == pytest.approx(base.speed * 0.8)
    assert shaped.clause_breath == pytest.approx(0.5)


def test_a_named_feeling_is_not_re_timed():
    named = tts.preset("warm", tts.Delivery(emotion="sad", pace=1.0, breath=0.0))
    assert named.speed == pytest.approx(tts.preset("warm").speed)
