"""A feeling draws the phone as close as it draws the panel.

The panel builds a clause's breath from the character and the feeling together
(`0.6 * char + 0.6 * feeling`). The phone had the character's only, so a seductive
line drew no closer than the character alone allowed: on Warm the base was 0.42
where the panel has 0.6 * (0.45 + 0.72) = 0.702. EMOTION_BREATH carries the
panel's twelve numbers; this test keeps them equal.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()


def _panel_breaths() -> dict:
    body = PANEL[PANEL.index("const EMOTIONS = {"):]
    body = body[:body.index("\n  };")]
    starts = [(m.group(1), m.start()) for m in re.finditer(r"\n    (\w+): \{", body)]
    out = {}
    for i, (name, at) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(body)
        m = re.search(r"breath: ([\d.]+)", body[at:end])
        if m:
            out[name] = float(m.group(1))
    return out


def _phone_breaths() -> dict:
    body = PHONE[PHONE.index("const EMOTION_BREATH"):]
    body = body[:body.index("\n};")]
    return {k: float(v) for k, v in re.findall(r"(\w+): ([\d.]+)", body)}


def test_the_phone_draws_every_feeling_as_close_as_the_panel():
    panel, phone = _panel_breaths(), _phone_breaths()
    assert panel, "no breaths read from the panel"
    assert phone == panel, sorted(set(panel.items()) ^ set(phone.items()))


@pytest.mark.parametrize("closer,closer_than", [("tired", "focused"), ("seductive", "focused"),
                                                ("sad", "urgent")])
def test_the_closer_feelings_are_the_closer_ones(closer, closer_than):
    phone = _phone_breaths()
    assert phone[closer] > phone[closer_than]


def test_the_base_weighs_both():
    line = [l for l in PHONE.splitlines() if "breath: clamp(" in l][0]
    assert "0.6 * (mood.breath + (EMOTION_BREATH[feeling] ?? 0))" in line, line
