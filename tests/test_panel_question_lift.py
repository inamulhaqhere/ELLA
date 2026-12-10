"""A question lifts as far in a tired voice as the server puts it — everywhere.

clause_delivery() in server/tts.py scales the question lift by the feeling
(0.5 clipped, 0.85 soft, 1.45 pushed, 1.2 plain). The phone does it in askLift()
and the panel in clausePitchOffset() x askScale(); the phone had been fixed, the
panel still returned a flat 1.2 whatever she felt. The tables are read from the
files, so the test cannot drift from either.
"""
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()

FEELINGS = {"annoyed": 0.5, "tired": 0.85, "excited": 1.45, "warm": 1.2}


def _panel_ask(clause: str, feeling: str) -> float:
    """The pitch contour the panel's shape() builds for one clause, from node."""
    def fn(name: str) -> str:
        start = PANEL.index(f"function {name}(")
        i, depth = PANEL.index("{", start), 0
        while i < len(PANEL):
            depth += {"{": 1, "}": -1}.get(PANEL[i], 0)
            i += 1
            if depth == 0:
                return PANEL[start:i]
        raise AssertionError(f"unbalanced braces in {name}")

    sets = "\n".join(re.findall(r"const (?:CLIPPED|SOFT|PUSHED)_FEELINGS = new Set\(\[[^\]]*\]\);", PANEL))
    helpers = "\n".join(fn(n) for n in ("clausePitchOffset", "askScale", "clauseDrift"))
    script = f"""{sets}
const CLAUSE_PITCH = {{ question: 1.2, exclaim: 0.9, lead: 0.4, stop: -0.8 }};
{helpers}
console.log(JSON.stringify(clausePitchOffset({clause!r}, 0, true, {feeling!r})));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return float(out.stdout)


@pytest.mark.parametrize("feeling,expected", FEELINGS.items())
def test_a_question_lifts_by_the_server_amount_on_the_panel(feeling, expected):
    clause = "Aa jao?"
    lift = _panel_ask(clause, feeling)
    plain = _panel_ask(clause, "focused")
    # A question's contour is the lift alone (the drift is ±0.2 and cancels
    # between two feelings on the same text).
    assert lift - plain == pytest.approx(expected - 1.2, abs=0.02)
