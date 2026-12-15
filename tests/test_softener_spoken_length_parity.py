"""The softener measures the line she says, not the markdown around it.

`humanised()` on both clients runs on the spoken text, so the 26-character "…"
and the 70-character mid-clause comma are judged on the words a listener hears.
The server judged the raw clause instead: a bolded five-word reply (27 raw, 22
spoken) stayed clipped through the server while the panel gave it "…", and a
backticked file name (22 raw, 43 spoken) got a trailing "…" that neither client
gives it. `clause_softener()` now measures `speakable(text)`, and still puts the
marks back into the text as written so the feeling read from the raw line (an
emoji heart) survives.
"""
import json
import pathlib
import subprocess

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

LINES = [
    "**Bilkul theek hai na yaar**",
    "`server/tts.py` theek hai",
    "Haan",
    "Theek hai.",
    "**Haan yaar \u2764\ufe0f**",
    "api aur url theek hai",
    "Kal subah chai peete hain aur baat karte hain phir ghoomne chalte hain kahin door",
    "Aaj main tumse kuch kehna chahti hoon aur woh baat bahut zaroori hai tumhare liye",
    "Suno:",
]


def _block(src, marker):
    i = src.index(marker)
    depth, k = 0, src.index("{", i)
    while k < len(src):
        depth += {"{": 1, "}": -1}.get(src[k], 0)
        k += 1
        if depth == 0:
            return src[i:k]
    raise AssertionError(f"unbalanced braces in {marker}")


def _node(script):
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _panel(lines=LINES):
    ext = PANEL[PANEL.index("const EXT ="):]
    ext = ext[:ext.index("\n") + 1]
    body = (_block(PANEL, "const ACRONYMS = {") + "\n" + ext
            + _block(PANEL, "function spokenText(") + "\n" + _block(PANEL, "function humanised("))
    return _node(body + "\nconsole.log(JSON.stringify(" + json.dumps(lines)
                 + ".map(t => humanised(spokenText(t)))));")


def _phone(lines=LINES):
    src = PHONE[PHONE.index("const ACRONYMS"):]
    src = src[:src.index("\n};") + 3].replace(": Record<string, string>", "")
    months = PHONE[PHONE.index("const MONTHS ="):]
    months = months[:months.index("];") + 2]
    said = _block(PHONE, "function speaksAloud(").replace("(text: string)", "(text)")
    return _node(src + "\n" + months + "\n" + _block(PHONE, "function spokenDate(")
                 + "\n" + said
                 + "\n" + _block(PHONE, "function heardLength(")
                 + "\n" + _block(PHONE, "function breathPoint(")
                 + "\n" + _block(PHONE, "function humanised(")
                 + "\nconsole.log(JSON.stringify(" + json.dumps(lines)
                 + ".map(t => humanised(speaksAloud(t)))));")


def test_all_three_soften_a_line_the_same_way():
    for line, panel, phone in zip(LINES, _panel(), _phone()):
        said = tts.speakable(tts.clause_softener(line))
        assert panel == said, line
        assert phone == said, line


def test_a_bolded_short_line_trails_off():
    line = "**Bilkul theek hai na yaar**"
    assert tts.speakable(tts.clause_softener(line)).endswith("…")


def test_a_backticked_long_line_does_not():
    line = "`server/tts.py` theek hai"
    assert not tts.speakable(tts.clause_softener(line)).endswith("…")


def test_the_mark_lands_in_the_text_as_written():
    """The feeling is read from the raw line, so the emoji has to survive."""
    out = tts.clause_softener("**Haan yaar \u2764\ufe0f**")
    assert "\u2764" in out
    # Inside the marks: the star strip runs after the "…" is placed, so a marked
    # short line keeps its closing star after the ellipsis, not before it.
    assert out.endswith("…**")


def test_a_long_line_takes_one_breath_on_every_layer():
    line = LINES[6]
    assert tts.speakable(tts.clause_softener(line)).count(",") == 1
    assert _panel([line])[0].count(",") == 1
    assert _phone([line])[0].count(",") == 1
