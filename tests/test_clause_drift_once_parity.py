"""A plain clause bends by one drift on the panel, not two.

`shape()` builds a clause's pitch as `base + contour * arc + drift`, where
`drift` is `clauseDrift()` — the server's `clause_drift`, under a quarter tone.
The plain-clause branch of `clausePitchOffset()` returned a drift of its own
(amplitude 0.4, ±0.08, counted in UTF-16 units) instead of 0, so every plain
clause on the panel carried two: "main aa raha hoon" bent 0.364 semitones where
the server and the phone bent 0.161, and "aaj mausam acha hai" ended up above
the note instead of below it.

The server's `lift` is 0 for a plain clause and the phone's `contour` returns 0,
so the panel returns 0 too and the one drift is the only bend.
"""
import json
import pathlib
import subprocess

from server import tts

PANEL = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"
PLAIN = ["aaj mausam acha hai", "chai bana do", "kal milte hain", "theek hai yaar",
         "main aa raha hoon", "abhi thodi der"]
MARKED = {"question": "kya tum aa rahe ho?", "exclaim": "wow kya baat hai!",
          "colon": "teen cheezein:", "close": "theek hai."}


def _offsets(lines: list[str], last: int) -> list[float]:
    script = (
        "const fs=require('fs');"
        f"const src=fs.readFileSync({json.dumps(str(PANEL))},'utf8');"
        "globalThis.window=globalThis;"
        "globalThis.document={addEventListener(){},querySelector(){return null;}};"
        "globalThis.localStorage={getItem(){return null;},setItem(){}};"
        "globalThis.ELLA={};"
        "new Function(src)();"
        "const V=globalThis.ELLA.voice;"
        f"const lines={json.dumps(lines)};"
        "const out=[];"
        f"for(const L of lines) out.push([0,1,2,{last}].map(i=>V.clausePitchOffset(L,i,i===_LAST,'warm')));"
        "console.log(JSON.stringify(out));"
    ).replace("_LAST", str(last + 1))
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


def test_a_plain_clause_carries_no_contour_of_its_own():
    for line, offsets in zip(PLAIN, _offsets(PLAIN, 1)):
        assert offsets == [0, 0, 0, 0], line


def test_the_marks_still_lift_and_settle():
    offsets = _offsets(list(MARKED.values()), 1)
    for (name, line), row in zip(MARKED.items(), offsets):
        # A closing full stop only settles on the last clause, so any position in
        # the row carrying the mark is enough.
        assert any(value != 0 for value in row), (name, line)


def test_the_server_bends_a_plain_clause_by_one_drift():
    base = tts.Delivery(pitch=0.0, pace=1.0, breath=0.0)
    for line in PLAIN:
        shaped = tts.clause_delivery(line, 1, 4, base=base, character="warm")
        assert shaped.pitch == tts.clause_drift(line, 1), line
