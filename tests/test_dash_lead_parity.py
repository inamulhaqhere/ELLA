"""A dash announces what follows, like a colon: the pace and the lift read it.

`pauseAfter()` holds a colon or a dash longer than a comma, and the pace and the
clause's own lift took the same branch — on the phone. The panel and the server
read only the colon, so a closing line trailing off "Theek hai —" kept its pace
and its lead-in lift on the phone but slowed to 0.9 and stayed flat on the panel
and through the server (32 clauses of a 200-clause sweep).

All three read the dash now: `COLON_END` keeps its dash in `web/src/voice.ts`,
`lead` in `js/voice.js` gained a dash arm, and `clause_delivery()` in
`server/tts.py` ends-on a dash the way it ends-on a colon.
"""
import pathlib

from server.tts import Delivery, clause_delivery

ROOT = pathlib.Path(__file__).resolve().parents[1]
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()
PANEL = (ROOT / "js" / "voice.js").read_text()


def _delivery(line: str) -> tuple[float, float]:
    d = clause_delivery(line, 0, 1, Delivery(), character="playful", overall="playful")
    return (round(d.pace, 4), round(d.pitch, 4))


def test_the_phone_reads_the_dash_in_one_constant():
    """The pause, the pace and the lift take the same branch there."""
    assert "const COLON_END = /[:：—–]$/;" in PHONE
    assert "else if (COLON_END.test(s)) ms = 240;" in PHONE
    assert "COLON_END.test(said) ? 0.98" in PHONE
    assert "COLON_END.test(said) ? 0.4" in PHONE


def test_the_panel_reads_the_dash_too():
    assert "const lead = /[:：]" in PANEL
    assert "/[—–][\"'”’)\\]]*$/.test(String(clause || '').trim())" in PANEL


def test_a_dash_ended_clause_is_a_lead_in_on_the_server():
    dash = _delivery("Theek hai —")
    colon = _delivery("Theek hai:")
    stop = _delivery("Theek hai.")
    # Same pace as a colon lead-in, and none of the closing decay.
    assert abs(dash[0] - colon[0]) < 0.05
    assert dash[0] > stop[0] + 0.05


def test_a_dash_takes_the_lead_in_lift_on_the_server():
    dash = _delivery("Theek hai —")
    stop = _delivery("Theek hai.")
    assert dash[1] > 0.2 > stop[1]
