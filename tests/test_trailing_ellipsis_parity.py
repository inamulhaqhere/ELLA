"""A written "…" lifts the note 0.4 on every layer.

`clause_delivery` reads `trailing` from the written clause and lifts the pitch
0.4 semitones for it. Neither client made that lift, so "theek hai…" sat 0.4
semitones lower on the panel and the phone than through the server.

The breath stays tied to what is spoken — the softener's "…" included — as both
clients already read it (`trailingBreath` in js/voice.js, `trailing` in
web/src/voice.ts); the server now reads its breath from the spoken text too.
"""
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"
PHONE = ROOT / "web" / "src" / "voice.ts"


def test_the_server_lifts_a_written_ellipsis_by_four_tenths():
    base = tts.Delivery(pitch=0.0, pace=1.0, breath=0.0)
    for line in ("theek hai…", "kal milte hain...", "soch rahi hoon…"):
        shaped = tts.clause_delivery(line, 1, 4, base=base, character="warm")
        assert shaped.pitch == tts.clause_drift(line, 1) + 0.4, line


def test_the_server_does_not_lift_a_clause_that_only_earned_its_ellipsis():
    base = tts.Delivery(pitch=0.0, pace=1.0, breath=0.0)
    for line in ("haan", "chalo", "theek hai"):
        assert tts.clause_softener(line).endswith("…"), line
        shaped = tts.clause_delivery(line, 1, 4, base=base, character="warm")
        assert shaped.pitch == tts.clause_drift(line, 1), line


def test_the_server_leans_in_on_a_clause_that_earned_its_ellipsis():
    base = tts.Delivery(pitch=0.0, pace=1.0, breath=0.0)
    earned = tts.clause_delivery("haan", 1, 4, base=base, character="warm")
    plain = tts.clause_delivery("haan.", 1, 4, base=base, character="warm")
    assert earned.breath - plain.breath == pytest.approx(0.30)


def test_both_clients_lift_the_written_ellipsis():
    panel = PANEL.read_text()
    assert re.search(r"const writtenTrailing = /\(\\u2026\|\\\.\\\.\\\.\)\$/\.test\(written\)", panel), "panel"
    assert "(writtenTrailing ? 0.4 : 0)" in panel, "panel lift"
    assert "const trailingBreath = /(\\u2026|\\.\\.\\.)$/.test(spoken) ? 0.30 : 0;" in panel, "panel breath"

    phone = PHONE.read_text()
    assert 'const writtenTrailing = /…$|\\.\\.\\.$/.test(said.replace(/[*_`~]+$/, ""));' in phone, "phone"
    assert "(writtenTrailing ? 0.4 : 0)" in phone, "phone lift"
    assert 'const trailing = /…$|\\.\\.\\.$/.test(spoken.replace(/[*_`~]+$/, ""));' in phone, "phone breath"
