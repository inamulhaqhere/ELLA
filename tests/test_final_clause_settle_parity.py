"""Only a clause that ends on a full stop settles, on every layer.

The panel's `clausePitchOffset()` settles a closing clause when it is the last
one *and* ends on a mark (`[.!۔।。]`); a last clause with no mark is a trailing
thought, and a written "…" lifts it 0.4 instead. The server and the phone took
`isLast` alone as the closing test, so "theek hai" sank 0.8 semitones there and
stood still on the panel, and "theek hai…" arrived 0.4 below the note on the two
of them against 0.4 above it on the panel. Both now settle only a marked close;
the pace still uses the position, as it always did.
"""
import json
import pathlib
import subprocess

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

# The last clause of a four-clause reply, in each ending she writes.
LINES = ["theek hai.", "theek hai", "theek hai\u2026", "aa jao?", "abhi ja!", "Suniye:"]

# The panel keeps its question scale as a fraction of 1.2 rounded to two
# decimals (sad 0.71 → 0.852 semitones), the server as the semitone (0.85): the
# 0.002 either way is the table's precision, not a shaped mark.
SCALE_ROUNDING = 0.005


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


def _panel_pitch(cases):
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
              + ".map(([s, e, i, last, n]) => shape(s, e, cfg, i, last, n).pitch)));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _cases(feelings=("warm", "sad", "annoyed", "excited")):
    return [[line, feeling, 3, True, 4] for feeling in feelings for line in LINES]


def test_the_last_clause_lands_on_the_same_note_on_both_layers():
    cases = _cases()
    panel = _panel_pitch(cases)
    for (line, feeling, _, _, _), pitch in zip(cases, panel):
        server = tts.clause_delivery(line, 3, 4,
                                     base=tts.Delivery(pitch=0.0, pace=1.0, breath=0.0),
                                     character="", overall=feeling)
        # The panel's own feeling height is applied where its provider is built.
        gap = (pitch - tts.EMOTION_PITCH[feeling]) - server.pitch
        assert abs(gap) <= SCALE_ROUNDING, (line, feeling, gap)


def test_a_marked_close_settles_by_a_tenth_of_the_arc():
    arc = tts.clause_arc(3, 4)
    contour = _panel_pitch([["theek hai.", "warm", 3, True, 4]])[0] - tts.EMOTION_PITCH["warm"]
    assert contour - tts.clause_drift("theek hai.", 3) == pytest.approx(-0.8 * arc, abs=1e-9)


def test_an_unmarked_close_does_not_settle():
    contour = _panel_pitch([["theek hai", "warm", 3, True, 4]])[0] - tts.EMOTION_PITCH["warm"]
    assert contour - tts.clause_drift("theek hai", 3) == pytest.approx(0.0, abs=1e-9)


def test_a_trailing_thought_lifts_instead_of_sinking():
    line = "theek hai\u2026"
    contour = _panel_pitch([[line, "warm", 3, True, 4]])[0] - tts.EMOTION_PITCH["warm"]
    assert contour - tts.clause_drift(line, 3) == pytest.approx(0.4, abs=1e-9)


def test_the_other_two_layers_settle_only_a_marked_close():
    server = (ROOT / "server" / "tts.py").read_text()
    assert 'closing = last and tail.endswith((".", "\u3002", "\u0964", "\u06d4"))' in server
    assert "else settle if closing else 0.0)" in server
    assert "const closing = last && THOUGHT_END.test(said);" in PHONE
    assert ": closing ? settle : 0;" in PHONE
