"""The panel's clause marks are the server's size, not 1.44 of them.

`clausePitchOffset` was brought to the server's per-feeling lift (1.2 plain,
0.85 soft, 1.45 pushed, 0.5 clipped), but `shape()` then multiplied the whole
contour by `0.5 + cfg.intensity` — so a plain question lifted 1.44 semitones on
the panel against the server's and the phone's 1.2, and the same line changed
height depending on which path spoke it. This runs the panel's own `shape()`
and compares it with `clause_delivery()`.
"""
import re
import subprocess

import pytest

import pathlib

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()


def _fn(text: str, name: str) -> str:
    start = text.index(f"function {name}(")
    i, depth = text.index("{", start), 0
    while i < len(text):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
        if depth == 0:
            return text[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _panel_shape(clause: str, feeling: str, intensity: float = 0.7,
                 humanise: bool = True) -> dict:
    start = PANEL.index("const EMOTIONS = {")
    emotions = PANEL[start:PANEL.index("\n  };", start) + len("\n  };")].rstrip(";")
    sets = "\n".join(re.findall(r"const (?:CLIPPED|SOFT|PUSHED)_FEELINGS = new Set\(\[[^\]]*\]\);", PANEL))
    helpers = "\n".join(_fn(PANEL, n) for n in
                        ("wobble", "intensityArc", "clausePitchOffset", "askScale", "clauseDrift"))
    script = f"""const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const hash = () => 0;  // only pace jitter reads wobble; pitch is unaffected
const humanised = (s) => s;  // the clause is already short and plain here
{emotions}
{sets}
const CLAUSE_PITCH = {{ question: 1.2, exclaim: 0.9, lead: 0.4, stop: -0.8 }};
{helpers}
{_fn(PANEL, "shape")}
const cfg = {{ intensity: {intensity}, humanise: {str(humanise).lower()}, pace: 1, pitch: 0, breath: 0 }};
console.log(JSON.stringify(shape({clause!r}, {feeling!r}, cfg, 0, false, 2)));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    import json

    return json.loads(out.stdout)


@pytest.mark.parametrize("feeling", ["warm", "tired", "excited", "annoyed"])
def test_the_panel_mark_is_the_servers_mark(feeling):
    clause = "Aa jao?"
    shaped = _panel_shape(clause, feeling)
    panel_lift = shaped["pitch"] - shaped["drift"] - _panel_feeling_pitch(feeling)
    server = tts.clause_delivery(clause, 0, 2, tts.Delivery(emotion=feeling))
    server_lift = server.pitch - tts.clause_drift(clause, 0)
    # The per-feeling curves differ by up to ~0.08 between the layers; the
    # boost this test guards against was 20% (0.2 on a plain question).
    assert panel_lift == pytest.approx(server_lift, abs=0.1)
    assert shaped["pitch"] <= 2.0


def test_the_boost_is_gone():
    shape = _fn(PANEL, "shape")
    assert "(0.5 + intensity)" not in shape


def _panel_feeling_pitch(feeling: str) -> float:
    start = PANEL.index(f"    {feeling}: {{")
    block = PANEL[start:PANEL.index("\n    },", start)]
    return float(re.search(r"[ ,]pitch:\s*(-?[\d.]+)", block).group(1))


@pytest.mark.parametrize("feeling", ["seductive", "sad", "focused", "annoyed"])
def test_the_feeling_height_is_the_shared_number(feeling):
    """`EMOTION_PITCH` is the panel's `pitch` field; intensity is not part of it."""
    shaped = _panel_shape("Aa jao?", feeling, humanise=False)
    base = shaped["pitch"] - shaped["drift"]  # contour is 0 with humanise off
    assert base == pytest.approx(_panel_feeling_pitch(feeling), abs=0.001)


def test_the_character_intensity_does_not_move_the_pitch():
    shapes = [_panel_shape("Aa jao?", "sad", intensity=i) for i in (0.4, 1.0)]
    assert shapes[0]["pitch"] == pytest.approx(shapes[1]["pitch"], abs=0.001)
