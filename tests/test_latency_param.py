"""The panel does not buy latency with quality on the server's model.

ElevenLabs' `optimize_streaming_latency=3` is the roughest of its settings. The
panel appended it to every request, including its default `eleven_multilingual_v2`
— the model server/tts.py asks for and never sends the parameter with — so the
same key and voice came back cleaner through the server than from the panel.
Flash and turbo models are fast by design, so they keep it.
"""
import json
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
SERVER = (ROOT / "server" / "tts.py").read_text()


def _latency_param(model: str) -> str:
    start = PANEL.index("function latencyParam(")
    i, depth = PANEL.index("{", start), 0
    while i < len(PANEL):
        depth += {"{": 1, "}": -1}.get(PANEL[i], 0)
        i += 1
        if depth == 0:
            break
    body = PANEL[start:i]
    out = subprocess.run(["node", "-e", body + f"\nconsole.log(JSON.stringify(latencyParam({model!r})));"],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("model", ["eleven_multilingual_v2", "eleven_v3", "eleven_v4"])
def test_a_quality_model_is_asked_plainly(model):
    assert _latency_param(model) == ""


@pytest.mark.parametrize("model", ["eleven_flash_v2_5", "eleven_flash_v2", "eleven_turbo_v2_5"])
def test_a_fast_model_keeps_the_latency_dial(model):
    assert _latency_param(model) == "&optimize_streaming_latency=3"


def test_the_url_builds_the_parameter_instead_of_forcing_it():
    assert "latencyParam(model())" in PANEL
    assert "stream?optimize_streaming_latency=3&" not in PANEL


def test_the_server_never_sends_the_dial():
    """It is the reference the panel now matches."""
    assert "optimize_streaming_latency" not in SERVER
