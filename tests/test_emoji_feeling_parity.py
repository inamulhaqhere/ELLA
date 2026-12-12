"""A mark is the feeling itself, and every layer reads it the same way.

"❤" in a line of plain words was said flat on the panel, the phone and the
server: the emoji never reached the word cues at all, because cleaning drops
them before the voice sees the text, and the only caller holding the raw line
was nobody. A heart is one of the strongest things a reply can say, so the raw
line is now read for marks on all three layers (`EMOJI_WORDS`), one mark
counting two — the floor on its own.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from server import tts

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"
PHONE = ROOT / "web" / "src" / "voice.ts"

CORPUS = [
    "I love you ❤️",
    "Tum bahut cute ho 😍",
    "Aaj sad hoon 💔",
    "Hahaha 😂",
    "Bohot thak gaya 😴",
    "Mazaa aaya 🤩",
    "Sab theek hai 😊",
    "Bhai gussa mat kar 🤗",
    "Chill scene 😜",
    "Mitthi neend 😪",
]


def _js_function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _js_literal(src: str, name: str) -> str:
    """`const NAME = {...};` exactly, so a slice never drags in code after it."""
    start = src.index(f"const {name}")
    return src[start:src.index("};", start) + 2]


def _js_set(src: str, name: str) -> str:
    start = src.index(f"const {name}")
    return src[start:src.index("]);", start) + 3]


def _table(src: str, name: str) -> dict:
    literal = re.sub(r":\s*Record<[^>]*>", "", _js_literal(src, name)).rstrip(";")
    body = literal.split("=", 1)[1]
    out = subprocess.run(["node", "-e", f"console.log(JSON.stringify({body}))"],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _plain(block: str) -> str:
    return re.sub(r":\s*(string\[\]|Record<[^>]*>|Set<[^>]*>|string \| null|string|number|boolean)",
                  "", block)


def _panel(text: str) -> str:
    src = PANEL.read_text()
    script = "\n".join([
        re.search(r"const WORD = .*?;", src).group(0),
        _js_set(src, "NEGATIONS"),
        _js_set(src, "BEFORE_NEGATIONS"),
        _js_literal(src, "EMOTION_WORDS"),
        _js_set(src, "SELF_SUFFICIENT"),
        _js_literal(src, "EMOJI_WORDS"),
        *(_js_function(src, n) for n in ("negated", "hits", "cueWeight")),
        _js_function(src, "detectEmotion"),
    ]) + f"""
console.log(JSON.stringify(detectEmotion({json.dumps(text)})));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout) or ""


def _phone(text: str) -> str:
    src = PHONE.read_text()
    word = re.search(r"const WORD = .*?;", src).group(0)
    negations = _plain(src[src.index("const NEGATIONS"):src.index("const WORD")])
    script = "\n".join([
        word,
        _plain(_js_literal(src, "EMOTION_WORDS")),
        negations,
        _plain(_js_set(src, "SELF_SUFFICIENT")),
        _plain(_js_literal(src, "EMOJI_WORDS")),
        *(_plain(_js_function(src, n)) for n in ("negated", "hits", "cueWeight")),
        _plain(_js_function(src, "detectEmotion")),
    ]) + f"""
console.log(JSON.stringify(detectEmotion({json.dumps(text)})));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    if out.returncode != 0:
        pytest.fail(out.stderr)
    return json.loads(out.stdout) or ""


def test_the_mark_table_is_the_same_on_every_layer():
    server = {k: list(v) for k, v in tts.EMOJI_WORDS.items()}
    assert _table(PANEL.read_text(), "EMOJI_WORDS") == server
    assert _table(PHONE.read_text(), "EMOJI_WORDS") == server


@pytest.mark.parametrize("text", CORPUS)
def test_a_mark_carries_the_same_feeling_on_every_layer(text):
    assert tts.infer_emotion(text) == _panel(text) == _phone(text), text


def test_a_heart_is_a_feeling_although_cleaning_takes_it_out():
    assert tts.infer_emotion("I love you ❤️") == "seductive"
    assert "❤" not in tts.speakable("I love you ❤️")
    assert tts.infer_emotion("Aaj sad hoon 💔") == "sad"
    assert tts.infer_emotion("Thik hai") == ""
