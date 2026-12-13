"""The server stamps the same direction tags the panel stamps.

`providerText()` in js/voice.js puts one of the feeling's own tags in front of a
clause for models that read brackets as direction (`eleven_v3`/`v4`, and
`speech-2.8` for MiniMax), and an " [exhales]" into the middle of a long one.
The server kept a tag a client sent but never added one, so through the default
path — the one the phone and every bare caller use — a tag model never sighed,
chuckled or whispered: the same reply was said on the panel and read on the
server.

Three things have to hold for the two halves to agree: the same tag list per
feeling, the same deterministic hash, and the same gate (only tag models, never
a clause that already carries a tag).
"""
import json
import pathlib
import re
import subprocess
import shutil

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"


def _panel_tags() -> dict[str, list[str]]:
    text = PANEL.read_text()
    start = text.index("const EMOTIONS = {")
    body = text[start:text.index("\n  };", start)]
    heads = [(m.group(1), m.start()) for m in re.finditer(r"\n    ([a-z]+): \{", body)]
    rows = {}
    for i, (name, at) in enumerate(heads):
        end = heads[i + 1][1] if i + 1 < len(heads) else len(body)
        tags = re.search(r"tags: \[(.*?)\],", body[at:end])
        rows[name] = re.findall(r"'([^']*)'", tags.group(1))
    return rows


def test_the_server_stamps_every_tag_the_panel_stamps():
    panel = _panel_tags()
    assert set(panel) == set(tts.FEELING_TAGS), (
        sorted(set(panel) - set(tts.FEELING_TAGS)), sorted(set(tts.FEELING_TAGS) - set(panel)))
    for feeling, tags in panel.items():
        assert list(tts.FEELING_TAGS[feeling]) == tags, feeling


def test_every_stamped_tag_is_one_the_panel_knows():
    for feeling, tags in tts.FEELING_TAGS.items():
        for tag in tags:
            assert tag.strip("[]") in tts.SUPPORTED_TAGS, (feeling, tag)


def test_the_hash_is_the_panels_hash():
    """"Kya baat hai 😄" must pick the tag the panel picks, not a code-point one.

    JavaScript hashes UTF-16 code units, so an astral character counts twice.
    Hashing code points instead sent an emoji line to a different tag than the
    panel chose for it.
    """
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    lines = ["Aa jao?", "Main tumse pyar karti hoon.", "Kya baat hai 😄",
             "नमस्ते, कैसे हो?", "Tumhe bahut miss kar rahi thi.", "Hmm..."]
    script = """
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const grab = (name) => {
  const i = src.indexOf(`  function ${name}(`);
  const j = src.indexOf('\\n  }\\n', i);
  return src.slice(i, j + 4);
};
const api = new Function(grab('hash') + grab('wobble') + '\\nreturn {hash, wobble};')();
const lines = JSON.parse(fs.readFileSync(0, 'utf8'));
console.log(JSON.stringify(lines.map((t) => ['tag', 'breath'].map((s) => api.wobble(t, s)))));
"""
    js = json.loads(subprocess.run(["node", "-e", script, str(PANEL)],
                                   input=json.dumps(lines), capture_output=True,
                                   text=True, check=True).stdout)
    for line, row in zip(lines, js):
        mine = [tts.wobble(line, s) for s in ("tag", "breath")]
        for got, want in zip(mine, row):
            assert got == pytest.approx(want, abs=1e-12), line


def _preset(feeling: str) -> tts.Preset:
    return tts.Preset(**{**tts.preset("warm").__dict__, "emotion": [feeling]})


@pytest.mark.parametrize("model", ["eleven_v3", "eleven_v4", "speech-2.8-turbo"])
def test_a_tag_model_gets_one_of_the_feelings_tags(model):
    out = tts.tagged_text("Aa jao, jaldi aa jao?", _preset("seductive"), model)
    tag = re.match(r"\[([^\[\]]+)\] ", out)
    assert tag, out
    assert tag.group(1) in tts.SUPPORTED_TAGS
    assert f"[{tag.group(1)}]" in tts.FEELING_TAGS["seductive"]
    assert out.endswith("Aa jao, jaldi aa jao?")


def test_a_long_line_gets_a_breath_in_the_middle():
    long_line = ("Bohot lamba sentence hai, isme kai saare shabd hain jo muzakara ke liye "
                 "zaroori hain, aur phir bhi khatam nahi hota?")
    out = tts.tagged_text(long_line, _preset("tired"), "eleven_v3")
    assert out.startswith("[")
    breath = tts.wobble(long_line, "breath") < -0.1
    assert (" [exhales]" in out) is breath, out


@pytest.mark.parametrize("model", ["eleven_multilingual_v2", "eleven_turbo_v2_5", "speech-02-hd"])
def test_an_untaggable_model_is_left_alone(model):
    assert tts.tagged_text("Aa jao?", _preset("seductive"), model) == "Aa jao?"


def test_a_clause_that_already_carries_a_tag_is_not_stamped_twice():
    said = "[whispers] Aa jao?"
    assert tts.tagged_text(said, _preset("seductive"), "eleven_v3") == said


def test_a_feeling_with_no_tags_gets_none():
    assert tts.tagged_text("Aa jao?", _preset("focused"), "eleven_v3") == "Aa jao?"


def test_the_elevenlabs_body_carries_the_tag_and_the_untaggable_one_does_not():
    p = _preset("seductive")
    assert tts.elevenlabs_body("Aa jao?", p, "eleven_v3")["text"].startswith("[")
    assert tts.elevenlabs_body("Aa jao?", p, "eleven_multilingual_v2")["text"] == "Aa jao?"


def test_the_minimax_body_carries_the_tag_as_an_interjection():
    p = _preset("sad")
    text = tts.minimax_body("Aa jao?", p, "speech-2.8-turbo")["text"]
    assert text.startswith("(sighs) "), text
