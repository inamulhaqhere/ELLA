"""The phone leaves the same silence between clauses as the panel.

pauseAfter() in js/voice.js sets every gap: a trailing thought waits longest, a
full stop ends a thought, a question waits, a colon is held longer than a comma,
a line that opens with an opener is led into, and the feeling stretches or
shortens the lot, clamped to 40..420 ms. The phone held roughly double (question
300 against 150, comma 180 against 65, full stop 290 against 175), had no opener
hold and no clamp, so the same reply breathed twice as slowly there.

Both functions are read from the files and run in node on the same clauses. The
feeling factor is neutral here (both tables were already equal): what this pins
is the base gap, its order and the opener hold.
"""
import json
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

PAIRS = [
    ("Theek hai.", "So ab batao."),      # full stop, then an opener
    ("Kya karun?", "Batao na."),        # question
    ("Ruko…", "Kuch sochun."),          # trailing thought
    ("Dekho:", "Yeh kaam aise hota hai."),   # colon
    ("Aur,", "phir kya?"),              # comma
    ("Chalo-", "ab chalein."),          # dash
    ("Bas!", "Ab so jao."),             # exclamation
    ("Haan", "theek hai"),              # no mark at all
]


def _body(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _regexes(src: str) -> str:
    return "\n".join(re.findall(
        r"const (?:QUESTION_END|THOUGHT_END|COLON_END|SOFT_END|OPENER) = .*;", src))


def _gaps(src: str) -> list:
    """One run of that layer's pauseAfter over every pair, feeling neutral."""
    script = ("const clamp = (v, a, b) => Math.max(a, Math.min(b, v));\n"
              "const PAUSE_FEELING = {}; const FEELING_PAUSE = {};\n"
              "const detectEmotion = () => '';\n"
              + _regexes(src) + "\n" + _body(src, "pauseAfter") + "\n"
              + "const pairs = " + json.dumps(PAIRS) + ";\n"
              + "console.log(JSON.stringify(pairs.map(p => pauseAfter(p[0], p[1], ''))));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_phone_holds_the_panel_gap_for_every_kind_of_clause():
    assert _gaps(PHONE) == _gaps(PANEL)


def test_the_gap_is_the_panel_one_in_detail():
    """Named so a failure says which gap moved, not just that the list differs."""
    phone, panel = _gaps(PHONE), _gaps(PANEL)
    for (clause, nxt), mine, theirs in zip(PAIRS, phone, panel):
        assert mine == theirs, f"{clause!r} before {nxt!r}: phone {mine}, panel {theirs}"


@pytest.mark.parametrize("clause,next_clause,expected", [
    ("Theek hai.", "So ab batao.", 215),   # full stop 175 + opener 40
    ("Kya karun?", "Batao na.", 150),      # question
    ("Ruko…", "Kuch sochun.", 230),        # trailing thought
    ("Aur,", "phir kya?", 65),             # comma
    ("Haan", "theek hai", 55),             # no mark
])
def test_the_phone_holds_what_a_person_holds(clause, next_clause, expected):
    """The panel's documented numbers, spelled out once."""
    i = PAIRS.index((clause, next_clause))
    assert _gaps(PHONE)[i] == expected


REPLY = "Chal theek hai, dekh leti hoon. Thak gayi hoon yaar."
FIRST_CLAUSE = "Chal theek hai, dekh leti hoon"
SECOND_CLAUSE = "Thak gayi hoon yaar."


def _gaps_feeling(src: str, feeling: str) -> list:
    """The same run with the reply's feeling in force, the phone's
    `pauseAfter(clause, next, overall)` with `overall` from the whole reply."""
    tables = "\n".join(re.findall(
        r"const (?:PAUSE_FEELING|FEELING_PAUSE)(?:: Record<string, number>)? = \{[\s\S]*?\};",
        src)).replace(": Record<string, number>", "")
    script = ("const clamp = (v, a, b) => Math.max(a, Math.min(b, v));\n"
              + tables + "\n"
              "const detectEmotion = (s) => s.includes('Thak gayi') ? 'tired' : '';\n"
              + _regexes(src) + "\n" + _body(src, "pauseAfter") + "\n"
              + "const pairs = " + json.dumps([(FIRST_CLAUSE, SECOND_CLAUSE)]) + ";\n"
              + "console.log(JSON.stringify(pairs.map(p => pauseAfter(p[0], p[1], "
              + json.dumps(feeling) + "))));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_cueless_clause_hangs_inside_a_feeling_reply_on_both_layers():
    """The clause carries no cue of its own, so the reply's tired must hold the
    gap on the panel the way the phone's `|| overall` always did: 55 -> 71."""
    tired = round(55 * 1.3)
    assert _gaps_feeling(PHONE, "tired") == [tired]
    assert _gaps_feeling(PANEL, "tired") == [tired]
    assert _gaps_feeling(PANEL, "") == [55]
