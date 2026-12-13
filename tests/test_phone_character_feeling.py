"""A clause with no feeling of its own borrows the reply's, then the character's.

The panel's `speak()` shapes each clause with `local || overall`, where
`overall = detectEmotion(raw) || cfg.emotion` — the whole reply's feeling, then
the character's. The phone shaped a clause by its own words alone and read a
neutral one as no feeling: Night lost seductive's loudness (0.72), breath (0.72)
and height (−0.08) and said that clause at a flat 1.0, further from the
microphone than the panel's.
"""
import json
import pathlib
import re
import subprocess

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PHONE = ROOT / "web" / "src" / "voice.ts"
PANEL = ROOT / "js" / "voice.js"


def _panel_characters() -> dict[str, str]:
    text = PANEL.read_text()
    start = text.index("const CHARACTERS = {")
    body = text[start:text.index("\n  };", start)]
    return dict(re.findall(r"\n    ([a-z]+): \{[^\n]*?emotion: '([a-z]+)'", body))


def _const(src: str, name: str) -> str:
    start = src.index(f"const {name}")
    out = []
    for line in src[start:].splitlines(keepends=True):
        out.append(line)
        if line.strip().endswith(";"):
            break
    return "".join(out)


def _function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _plain(block: str) -> str:
    return re.sub(r":\s*(Record<[^>]*>|string|number)\s*=", " =", block)


def test_the_phone_carries_the_panels_character_feelings():
    src = PHONE.read_text()
    body = _const(src, "CHARACTER_FEELING")
    rows = dict(re.findall(r"([a-z]+): \"([a-z]+)\"", body))
    assert rows == _panel_characters()


def test_the_clause_borrows_the_reply_then_the_character():
    src = PHONE.read_text()
    line = re.search(r"const feeling = ([^;]+);", src)
    assert line, "the feeling line moved"
    assert line.group(1).strip() == "detectEmotion(clause) || overall || CHARACTER_FEELING[character] || \"\""
    assert 'const overall = detectEmotion(parts.join(" ")) ?? "";' in src
    assert src.count(", overall);") == 2, "both contour calls must pass the reply's feeling"


def test_a_neutral_night_clause_is_as_quiet_on_the_phone_as_on_the_panel():
    src = PHONE.read_text()
    script = "\n".join([
        _plain(_const(src, "EMOJI_WORDS")),
        _plain(_const(src, "EMOTION_WORDS")),
        _plain(_const(src, "SELF_SUFFICIENT")),
        _plain(_const(src, "EMOTION_GAIN")),
        _plain(_const(src, "EMOTION_PITCH")),
        _plain(_const(src, "CHARACTER_FEELING")),
        _plain(_const(src, "NEGATIONS")),
        _const(src, "BEFORE_NEGATIONS"),
        _const(src, "WORD"),
        _plain(_function(src, "negated")),
        _plain(_function(src, "cueWeight")),
        _plain(_function(src, "hits")),
        _plain(_function(src, "detectEmotion")),
        """
const pick = (clause, overall, character) => {
  const feeling = detectEmotion(clause) || overall || CHARACTER_FEELING[character] || "";
  return [feeling, EMOTION_GAIN[feeling] ?? 1, EMOTION_PITCH[feeling] ?? 0];
};
console.log(JSON.stringify([
  pick("Theek hai, dekhti hoon abhi.", "", "night"),
  pick("Theek hai, dekhti hoon abhi.", "", "warm"),
  pick("Theek hai.", detectEmotion("Main bohot udaas hoon aaj.") || "", "night"),
  pick("Main bohot udaas hoon aaj.", "", "night"),
]));""",
    ])
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    neutral_night, neutral_warm, borrowed, own = json.loads(out.stdout)
    assert neutral_night[0] == "seductive"
    assert neutral_night[1] == pytest.approx(tts.EMOTION_GAIN["seductive"])
    assert neutral_night[2] == pytest.approx(tts.EMOTION_PITCH["seductive"])
    assert neutral_warm[0] == "warm"
    assert borrowed[0] == "sad" and borrowed[1] == pytest.approx(tts.EMOTION_GAIN["sad"])
    assert own[0] == "sad"


def test_the_phones_tables_are_the_servers():
    src = PHONE.read_text()
    gain = dict(re.findall(r"([a-z]+): ([\d.]+),", _const(src, "EMOTION_GAIN")))
    pitch = dict(re.findall(r"([a-z]+): (-?[\d.]+)", _const(src, "EMOTION_PITCH")))
    for feeling, value in gain.items():
        assert float(value) == pytest.approx(tts.EMOTION_GAIN[feeling]), feeling
    for feeling, value in pitch.items():
        assert float(value) == pytest.approx(tts.EMOTION_PITCH[feeling]), feeling
