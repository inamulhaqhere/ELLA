"""A reply is broken into the same breaths on the panel, the phone and the server.

Two real differences were audible:

* A colon lead-in ("Suno:", "Note:") opens its own breath on the panel and the
  server, but the phone's splitter had no colon beat at all, so "Note: kal
  chhutti hai." was one breath there and two everywhere else. Its longer-clause
  rule looked for one and never matched: written bare, `(?<=:：)` is a fixed
  two-character sequence (a colon then a full-width colon), not a class.
* A closing quote after the stop belonged to the clause it closes on the panel,
  but was cut loose on the phone and the server and sent as a one-character
  clause said on its own with a pause: "Usne kaha, \"theek hai." | "\"".
"""
import json
import pathlib
import subprocess

from server.tts import clauses as server_clauses

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEXTS = [
    "Suno: ruko.",
    "Note: kal chhutti hai.",
    "Teen cheezein: pehla; doosra — teesra",
    "Yeh kaam aise hota hai: pehle suno, phir bolo; aur phir karo.",
    "Yeh 12:30 baje hoga.",
    "Website https://ella.ai pe hai.",
    "Usne kaha, \"theek hai.\"",
    "\"Chalo,\" usne kaha.",
    "Aa jao?",
    "Theek hai…",
    "Kal milte hain; phir baat karenge.",
    "Abhi error dekho: line 12 pe crash.",
    'Usne kaha: "Aa jao." Main aayi.',
    "Aur...to...kya?",
    "Haan—chalo abhi.",
    "Main—ek min.",
    "Haan;chalo.",
]


def _phone_bundle(tmp_path):
    """The phone's own `clauses()`, bundled exactly as it ships.

    Bare imports stay external and `web/node_modules` is linked beside the
    bundle, so it loads in node the way the app loads it in the browser.
    """
    (tmp_path / "node_modules").unlink(missing_ok=True)
    (tmp_path / "node_modules").symlink_to(ROOT / "web" / "node_modules")
    ts = tmp_path / "voice.ts"
    ts.write_text((ROOT / "web" / "src" / "voice.ts").read_text()
                  + "\nexport { clauses as __clauses };\n")
    out = tmp_path / "voice.mjs"
    built = subprocess.run(
        [str(ROOT / "web" / "node_modules" / ".bin" / "esbuild"), str(ts),
         "--bundle", "--format=esm", "--platform=node", "--packages=external",
         f"--outfile={out}", "--log-level=error"], capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    return out


def _phone_clauses(bundle, texts):
    script = f"""const m = await import({json.dumps(str(bundle))});
console.log(JSON.stringify({json.dumps(texts)}.map((t) => m.__clauses(t))));"""
    out = subprocess.run(["node", "--input-type=module", "-e", script],
                         capture_output=True, text=True, cwd=str(bundle.parent))
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _panel_clauses(texts):
    script = f"""const fs = require("fs");
const PANEL = fs.readFileSync("js/voice.js", "utf8");
const pick = (name) => {{
  const start = PANEL.indexOf("function " + name + "(");
  let i = PANEL.indexOf("{{", start), depth = 0;
  for (;;) {{
    depth += PANEL[i] === "{{" ? 1 : PANEL[i] === "}}" ? -1 : 0;
    i += 1;
    if (!depth) return PANEL.slice(start, i);
  }}
}};
const marks = PANEL.match(/const CLAUSE_PITCH = \\{{[^}}]*\\}};/)[0];
eval(marks + "\\n" + ["hash", "wobble", "intensityArc", "clausePitchOffset",
  "askScale", "clauseDrift", "humanised", "splitSentences"].map(pick).join("\\n"));
console.log(JSON.stringify({json.dumps(texts)}.map((t) => splitSentences(t))));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                         cwd=str(ROOT))
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_phone_splits_its_long_clauses_at_a_colon_too():
    phone = (ROOT / "web" / "src" / "voice.ts").read_text()
    # Bracketed, or the lookbehind asks for a colon *followed by* a full-width
    # colon and matches nothing.
    assert "(?<=[:：])\\s+" in phone
    assert "(?<=:：)\\s+" not in phone
    assert "/^[\"'”’)\\]]+$/.test(piece)" in phone


def test_the_server_keeps_a_closing_quote_with_its_sentence():
    assert server_clauses('Usne kaha, "theek hai."') == ['Usne kaha, "theek hai."']


def test_every_layer_breaks_a_reply_into_the_same_breaths(tmp_path):
    phone = _phone_clauses(_phone_bundle(tmp_path), TEXTS)
    panel = _panel_clauses(TEXTS)
    for text, said, typed, served in zip(TEXTS, phone, panel,
                                         [server_clauses(t) for t in TEXTS]):
        assert said == served == typed, (text, said, typed, served)


def test_a_long_sentence_without_punctuation_is_capped_at_the_same_word():
    long = " ".join(f"word{i}" for i in range(60)) + "."
    panel = _panel_clauses([long])[0]
    served = server_clauses(long)
    assert panel == served
    assert [len(c) for c in served] == [220, 189]
    assert all(len(c) <= 220 for c in panel)


def test_a_time_or_a_url_is_never_cut_at_its_colon(tmp_path):
    for text in ("Yeh 12:30 baje hoga.", "Website https://ella.ai pe hai."):
        for layer in (server_clauses(text), _panel_clauses([text])[0],
                      _phone_clauses(_phone_bundle(tmp_path), [text])[0]):
            assert layer == [text], (text, layer)
