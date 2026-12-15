"""A trailing thought is read from the clause as it is finally said.

The panel computes its trailing breath on the humanised text and accepts both
"…" and "...". The phone tested the raw clause with "/…$/" only, and
humanised() itself appends "…" to short lines — so "Haan" gained the breath on
the panel and not on the phone, and "Theek hai..." read as a flat full stop
there. This pins the phone to the panel's rule.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()
PANEL = (ROOT / "js" / "voice.js").read_text()


def test_the_phone_reads_the_humanised_text():
    assert "const spoken = humanised(said);" in PHONE
    assert r"""const trailing = /…$|\.\.\.$/.test(spoken.replace(/[*_`~]+$/, ""));""" in PHONE
    assert "/…$/.test(said)" not in PHONE


def test_the_panel_still_accepts_both_ellipses():
    assert r"const trailingBreath = /(\u2026|\.\.\.)$/.test(spoken) ? 0.30 : 0;" in PANEL
