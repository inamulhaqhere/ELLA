"""One clause runs at one tempo on every layer.

`wobble()` gives a line its fixed micro-variation, so a replayed clause sounds
the same twice. The panel and the phone take it at ±3% on the pace; the server
rode its *pitch* drift at ±8% instead — a different hash at a different
amplitude — so the same clause could run up to 6% apart on the server and on the
panel while both were "jittered". The server now takes the clients' wobble, at
the clients' amplitude.
"""
import json
import pathlib
import subprocess

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

LINES = ["Theek hai yaar", "Haan", "Aa jao?", "Chal theek hai, dekh leti hoon",
         "abhi ja!", "Suniye:", "theek hai\u2026", "main aa raha hoon"]


def _panel_wobble(lines, salt):
    start = PANEL.index("function hash(")
    body = PANEL[start:PANEL.index("\n  }", PANEL.index("function wobble(")) + 4]
    script = (body + "\nconst lines = " + json.dumps(lines) + ";\n"
              "console.log(JSON.stringify(lines.map(t => wobble(t, "
              + json.dumps(salt) + "))));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _flat_pace(monkeypatch, line, feeling, index=0, total=3):
    """The clause's pace with the tempo wobble switched off."""
    real = tts.wobble
    monkeypatch.setattr(tts, "wobble",
                        lambda text, salt: 0.0 if salt == "pace" else real(text, salt))
    try:
        return tts.clause_delivery(line, index, total,
                                   base=tts.Delivery(pace=1.0, pitch=0.0, breath=0.0),
                                   character="", overall=feeling).pace
    finally:
        monkeypatch.undo()


def test_the_server_wobbles_exactly_what_the_clients_wobble():
    assert [tts.wobble(line, "pace") for line in LINES] == _panel_wobble(LINES, "pace")


def test_the_server_runs_a_clause_on_the_clients_tempo_jitter(monkeypatch):
    wobble = _panel_wobble(LINES, "pace")
    for feeling in ("warm", "sad", "excited"):
        for line, w in zip(LINES, wobble):
            paced = tts.clause_delivery(line, 0, 3,
                                        base=tts.Delivery(pace=1.0, pitch=0.0, breath=0.0),
                                        character="", overall=feeling).pace
            flat = _flat_pace(monkeypatch, line, feeling)
            expected = flat * (1 + w * 0.03)
            if not 0.6 < expected < 1.4:
                continue
            assert paced == pytest.approx(expected, abs=1e-12), (line, feeling)


def test_the_old_drift_no_longer_sets_the_tempo():
    body = "server/tts.py"
    server = (ROOT / body).read_text()
    assert 'pace *= 1.0 + wobble(text, "pace") * 0.03' in server
    assert "pace *= 1.0 + drift * 0.08" not in server
    # The clients' own expression, so neither side can drift alone.
    assert "const jitter = human ? 1 + wobble(clause, 'pace') * 0.03 : 1;" in PANEL
    assert 'wobble(clause, "pace") * 0.03' in PHONE
