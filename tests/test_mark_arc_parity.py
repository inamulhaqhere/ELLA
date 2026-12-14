"""A clause's closing settle and its mark hurry travel only as far as the arc.

The server paces a clause `1 + (shape - 1) * arc` and the phone `1 + (rate - 1)
* arc`. The panel multiplied both steps flat (`0.9` and `1.03`), so the closing
line of a four-clause reply ran 0.9 there against their 0.914, and an opening
question 1.03 against 1.0258 — the panel hurried each marked clause by a
measurable amount the other two did not. Both steps now scale, and a plain
clause still sits at 1 whatever its position.

The two layers' own pace jitter is deliberately different (the panel's
`wobble`, the server's `clause_drift`), so the pace is compared through the
mark's own factor: the same sentence at two positions, where the jitter is one
and the same.
"""
import json
import pathlib
import subprocess

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

PLAIN = "kal subah ghar aa jaunga theek hai"
QUESTION = "kya kar rahe ho?"


def _block(src, marker):
    i = src.index(marker)
    j = src.index("{", i)
    depth = 0
    while j < len(src):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        j += 1
        if depth == 0:
            return src[i:j]
    raise AssertionError(f"unbalanced braces in {marker}")


def _panel_pace(cases):
    """`[clause, index, isLast, total]` per case, through the panel's `shape()`."""
    names = ("hash", "askScale", "clauseDrift", "wobble", "intensityArc",
             "clausePitchOffset", "humanised", "shape")
    sets = "".join(line + "\n" for line in PANEL.splitlines()
                   if line.strip().startswith(("const SOFT_FEELINGS", "const PUSHED_FEELINGS",
                                               "const CLIPPED_FEELINGS")))
    body = "\n".join([_block(PANEL, "const EMOTIONS = {"), _block(PANEL, "const CLAUSE_PITCH = {")]
                    + [_block(PANEL, f"function {n}(") for n in names])
    script = ("const clamp = (v, a, b) => Math.max(a, Math.min(b, v));\n" + sets + body
              + "\nconst cfg = {intensity: 1, humanise: true, pace: 1, pitch: 0, breath: 0};\n"
              + "console.log(JSON.stringify(" + json.dumps(cases)
              + ".map(([s, i, last, n]) => shape(s, 'warm', cfg, i, last, n).pace)));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_panel_scales_a_closing_line_by_the_arc():
    arc = tts.clause_arc(3, 4)
    first, last = _panel_pace([[PLAIN, 0, 0, 4], [PLAIN, 3, 1, 4]])
    assert last / first == pytest.approx(1 + (0.9 - 1) * arc, abs=1e-9)


def test_the_panel_scales_a_marks_hurry_by_the_arc():
    arc = tts.clause_arc(3, 4)
    first, last = _panel_pace([[QUESTION, 0, 0, 4], [QUESTION, 3, 1, 4]])
    assert last / first == pytest.approx((1 + 0.03 * arc) / (1 + 0.03 * tts.clause_arc(0, 4)), abs=1e-9)


def test_the_panel_does_not_bend_a_plain_clause_by_position():
    first, last = _panel_pace([[PLAIN, 0, 0, 4], [PLAIN, 3, 0, 4]])
    assert last == pytest.approx(first, abs=1e-9)


def test_the_other_two_layers_scale_by_the_arc():
    assert "1 + (rate - 1) * arc" in PHONE
    assert "(1.0 + (shape - 1.0) * arc)" in (ROOT / "server" / "tts.py").read_text()
