"""A colon leads in at the same pace on all three layers.

`"Suniye:"`, `"Yeh kaam aise hota hai:"` — a lead-in settles a touch before what
it announces. The server's `clause_delivery` holds it at 0.98 (`0.98 if lead`),
the panel's `shape()` the same (`lead ? 0.98 : 1`), and the phone's `contour` had
it only on the pitch it lifts (0.4), never on the pace: its `rate` went
question, exclamation, closing drop — so a colon-led clause was spoken at the
mark's plain pace there while the other two settled it.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()
SERVER = (ROOT / "server" / "tts.py").read_text()


def test_the_server_and_the_panel_hold_a_lead_in():
    assert "0.98 if lead" in SERVER
    assert "lead ? 0.98 : 1" in PANEL


def test_the_phone_holds_a_lead_in_too():
    rate = re.search(r"const rate = ([^;]+);", PHONE)
    assert rate, "the phone's rate line changed"
    line = rate.group(1)
    assert "COLON_END.test(said) ? 0.98" in line, line
    # A colon wins over the closing drop, as it does on the panel and the server:
    # a reply that ends on a lead-in is not a finished thought.
    assert line.index("COLON_END") < line.index("last ? 0.9")
