"""A streamed answer is said as close as the panel and the phone say it.

`/api/tts/stream` is handed a text and a style and nothing else (js/api.js:266),
so `clause_delivery()` in server/tts.py had to supply the per-clause numbers
itself. It built the pace from the feeling's shape alone and the breath from
zero, so a Night answer — the closest character, `breath: 0.78` — was streamed
at the panel's plain distance (base 0) while the panel and the phone mixed the
character's breath with the feeling's (`cfg.breath * 0.6 + profile.breath * 0.6`).
The tables below are read from js/voice.js, and the expected breath and pace are
built with the panel's own line, so a changed number on either side shows up.
"""
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()


def _panel_characters() -> dict:
    body = PANEL[PANEL.index("const CHARACTERS = {"):]
    body = body[:body.index("\n  };")]
    return {
        name: {"pace": float(pace), "breath": float(breath)}
        for name, breath, pace in re.findall(
            r"\n    (\w+): \{[^\n]*?breath: ([\d.]+), pace: ([\d.]+)", body
        )
    }


def _panel_emotions() -> dict:
    body = PANEL[PANEL.index("const EMOTIONS = {"):]
    body = body[:body.index("\n  };")]
    starts = [(m.group(1), m.start()) for m in re.finditer(r"\n    (\w+): \{", body)]
    out = {}
    for i, (name, at) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(body)
        chunk = body[at:end]
        out[name] = {"pace": float(re.search(r"pace:\s*([\d.]+)", chunk).group(1)),
                     "breath": float(re.search(r"breath:\s*([\d.]+)", chunk).group(1))}
    return out


def _phone_breath() -> dict:
    body = PHONE[PHONE.index("const CHARACTER_DELIVERY"):]
    body = body[:body.index("\n};")]
    starts = [(m.group(1), m.start()) for m in re.finditer(r"\n  (\w+): \{", body)]
    out = {}
    for i, (name, at) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(body)
        m = re.search(r"breath:\s*([\d.]+)", body[at:end])
        if m:
            out[name] = float(m.group(1))
    return out


TEXT = "Theek hai, dekhti hoon abhi."


def test_the_server_holds_the_characters_closeness():
    panel = {name: row["breath"] for name, row in _panel_characters().items()}
    assert panel, "no breath read from the panel"
    assert tts.CHARACTER_BREATH == panel
    assert _phone_breath() == panel


def test_a_streamed_clause_is_as_close_as_the_panel_says_it():
    """The panel's own line: `(cfg.breath * 0.6 + profile.breath * 0.6) * arc *
    (isLast ? 1.12 : 1)` plus the trailing, soft, pull-back, short and closing
    terms. Built here from the panel's tables, then compared with the server."""
    characters, feelings = _panel_characters(), _panel_emotions()
    soft = {"seductive", "caring", "sad", "apologetic", "tired"}
    pushed = {"excited", "happy", "playful", "urgent", "annoyed", "angry"}
    for style, cfg in characters.items():
        feeling = tts.BASE_FEELING[style]
        profile = feelings[feeling]
        for index, last in ((0, False), (2, True)):
            served = tts.clause_delivery(TEXT, index, 3, None, character=style)
            arc = tts.clause_arc(index, 3)
            expected = ((cfg["breath"] * 0.6 + profile["breath"] * 0.6) * arc
                        * (1.12 if last else 1.0)
                        + (0.20 if feeling in soft else 0.0)
                        - (0.20 if feeling in pushed else 0.0)
                        + (0.12 if last else 0.0))
            assert served.breath == pytest.approx(min(1.0, expected), abs=1e-6), (style, index)


def test_a_streamed_clause_moves_at_the_characters_and_the_feelings_pace():
    """The panel sends `shaped.pace / cfg.pace`, so its own pace is the
    character's (the preset's `speed`) times the feeling's; the streamed caller
    folded in neither, and a seductive Night line ran a tenth quick."""
    characters, feelings = _panel_characters(), _panel_emotions()
    for style, cfg in characters.items():
        feeling = tts.BASE_FEELING[style]
        for index, last in ((0, False), (2, True)):
            served = tts.preset(style, tts.clause_delivery(TEXT, index, 3, None, character=style))
            expected = (cfg["pace"] * feelings[feeling]["pace"]
                        * (0.9 if last else 1.0))
            assert served.speed == pytest.approx(expected, abs=0.02), (style, index)
