"""A sentence is kept whole to the same length on the panel as on the server.

`clauses()` in server/tts.py cuts a piece once it reaches `limit` (220) at a space.
The panel's splitter kept a sentence whole up to 240 and only then broke it at a
comma, so a 230-character sentence was one breath on the panel and two on the
server. The phone's 120 is its own: the browser voice has to start quickly and
cannot be fed a 220-character clause, so that number stays.

The panel and phone halves are read from their sources, since both splitters live
inside closures; the server half is called.
"""
import pathlib
import re

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"
PHONE = ROOT / "web" / "src" / "voice.ts"


def _panel_cap() -> int:
    text = PANEL.read_text()
    m = re.search(r"if \(s\.length <= (\d+)\) \{ capped\.push\(s\)", text)
    assert m, "the panel's long-sentence cap is gone"
    return int(m.group(1))


def test_the_panel_cap_is_the_servers_limit():
    assert _panel_cap() == 220
    import inspect
    assert inspect.signature(tts.clauses).parameters["limit"].default == 220


def test_the_server_cuts_a_long_sentence_at_a_space():
    long_line = " ".join(["shabd"] * 60)  # 359 characters, no punctuation
    pieces = tts.clauses(long_line)
    assert len(pieces) > 1
    # It cuts once the buffer has reached the limit, so a piece may overshoot by
    # the word that crossed it.
    assert all(len(p) <= 220 + 6 for p in pieces), [len(p) for p in pieces]


def test_the_phone_keeps_its_own_shorter_cap():
    text = PHONE.read_text()
    assert "if (s.length <= 120) { out.push(s); continue; }" in text
    assert _panel_cap() != 120
