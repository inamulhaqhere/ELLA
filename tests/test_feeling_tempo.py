"""The phone keeps the tempo a feeling is said at, like the panel and the server.

Every feeling carries a tempo (a tired line drags, an urgent one pushes). The
panel keeps it in EMOTIONS[feeling].pace and sends it to the providers; the phone
kept only the feeling's pitch, loudness and pause, so a tired or an urgent line
came out at the character's plain pace there. That is silent in any test that
does not read the numbers, hence this one: the table is compared entry by entry
and the two places that use it are checked.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()


def _panel_paces() -> dict:
    body = PANEL[PANEL.index("const EMOTIONS = {"):]
    body = body[:body.index("\n  };")]
    starts = [(m.group(1), m.start()) for m in re.finditer(r"\n    (\w+): \{", body)]
    out = {}
    for i, (name, at) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(body)
        m = re.search(r"pace:\s*([\d.]+)", body[at:end])
        if m:
            out[name] = float(m.group(1))
    return out


def _phone_paces() -> dict:
    body = PHONE[PHONE.index("const EMOTION_PACE"):]
    body = body[:body.index("\n};")]
    return {k: float(v) for k, v in re.findall(r"(\w+):\s*([\d.]+)", body)}


def test_the_phone_says_every_feeling_at_the_panel_tempo():
    panel, phone = _panel_paces(), _phone_paces()
    assert panel, "no paces read from the panel"
    assert phone == panel, sorted(set(panel.items()) ^ set(phone.items()))


def test_a_tired_line_drags_and_an_urgent_one_pushes():
    paces = _phone_paces()
    assert paces["tired"] < 0.95 < 1.05 < paces["urgent"]


def test_the_clause_pace_carries_the_feeling_on_the_phone():
    """`pace` is what `/api/tts` receives, so a table nobody multiplies in would
    still leave the phone flat."""
    contour = PHONE[PHONE.index("const delivery: Delivery = {"):]
    line = [l for l in contour.splitlines() if "pace: clamp(" in l][0]
    assert "feelingPace" in line, line


def test_the_browser_voice_reads_the_shape_not_the_bare_mark():
    """The browser voice had `characterPace * c.rate`, the mark alone — no arc,
    no feeling. The panel hands its browser voice the whole shaped pace."""
    assert "characterPace * c.delivery.pace" in PHONE
    assert "u.rate = characterPace * c.rate;" not in PHONE
