"""The phone places a clause at the same loudness the panel does.

clauseGain() in js/voice.js moves the level by where a clause sits and how it
ends (later clause quieter, question up, exclamation up and no closing fade,
closing line down, short line softer). The phone had a one-of-four table instead
(1.06 / 1.08 / 0.86 / 0.94), so a closing question came out 0.14 louder there
than on the panel and a middle clause 0.02 quieter. Both functions are read from
the files and run in node, so the test cannot drift from either.
"""
import json
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

CASES = [
    ("Aa jao?", 0, True),        # the opening question
    ("Aa jao?", 1, True),        # a closing question: the 0.14 gap
    ("Bas!", 0, True),           # a closing exclamation: no fade
    ("Theek hai.", 1, False),    # a middle statement
    ("Haan bilkul theek hai.", 2, True),   # a long closing line
    ("Hmm.", 0, True),           # short line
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


def _run(fn_src: str, cases) -> list:
    script = ("const clamp = (v, a, b) => Math.max(a, Math.min(b, v));\n"
              + fn_src + "\n"
              + "console.log(JSON.stringify("
              + json.dumps([c[0] for c in cases]) + ".map((s, i) => clauseGain(s, "
              + json.dumps([[c[1], c[2]] for c in cases]) + "[i][0], "
              + json.dumps([[c[1], c[2]] for c in cases]) + "[i][1]))));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("said,index,is_last", CASES)
def test_the_phone_places_a_clause_at_the_panel_level(said, index, is_last):
    panel = _run(_body(PANEL, "clauseGain"), [(said, index, is_last)])
    phone = _run(_body(PHONE, "clauseGain"), [(said, index, is_last)])
    assert phone == pytest.approx(panel, abs=0.001)
