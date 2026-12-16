"""OpenAI hears the clause's pace and the breath rule from the server too.

The panel's own OpenAI call writes the shaped numbers into the instruction
(`Pace 0.92x, pitch -2.00`) and, with humanise on, asks for breaths at the
commas (`js/voice.js`, the `provider === 'openai'` branch). The server's
`_openai` sent only the feeling's words, so a clause the client quickened or
slowed reached the steerable model with no pace at all. `openai_instructions()`
now appends the same numbers, gated on the preset's softening (what the
humanise toggle feeds).
"""
import dataclasses

from server import tts


def test_the_numbers_reach_the_instruction():
    p = tts._apply(tts.preset("playful"), tts.Delivery(pace=1.3, breath=0.2))
    text = tts.openai_instructions(p, "playfully, with a smile you can hear")
    assert f"Pace {p.speed:.2f}x" in text and "Pace 1.00x" not in text
    assert f"pitch {'+' if p.clause_pitch > 0 else ''}{p.clause_pitch:.2f}" in text
    assert text.startswith(tts.FEELING_INSTRUCTIONS[tts._feeling_key(p)])
    assert "Delivery:" not in text


def test_a_slowed_clause_tells_the_model_so():
    d = tts.Delivery(pace=0.7)
    p = tts._apply(tts.preset("night"), d)
    assert p.speed < tts.preset("night").speed
    assert f"Pace {p.speed:.2f}x" in tts.openai_instructions(p)


def test_a_softened_clause_asks_for_the_breaths():
    soft = dataclasses.replace(tts.preset("night"), softening=0.62)
    hard = dataclasses.replace(soft, softening=0.0)
    assert "breaths at commas" in tts.openai_instructions(soft)
    assert "breaths at commas" not in tts.openai_instructions(hard)


def test_openai_uses_the_helper():
    import inspect
    src = inspect.getsource(tts._openai)
    assert "openai_instructions(p, feeling)" in src


def test_the_panel_writes_the_swing_not_the_height():
    """The panel's own OpenAI instruction carries the same numbers as the server.

    It wrote `shaped.pitch`, which includes the character's base height (Night
    -2): the model was told "pitch -2.12" on a plain Night line while the
    server's `openai_instructions` wrote the clause's own swing (`clause_pitch`).
    """
    import json
    import pathlib
    import subprocess

    root = pathlib.Path(__file__).resolve().parents[1]
    js = r"""
const fs = require("fs");
let src = fs.readFileSync("js/voice.js", "utf8");
src = src.replace("window.ELLA.voice = api;",
  "api.__shape = shape; api.__chars = CHARACTERS; api.__emo = EMOTIONS;" +
  " api.__raw = fetchAudioRaw; api.__cfg = () => settings; window.ELLA.voice = api;");
globalThis.window = globalThis;
globalThis.document = { addEventListener(){}, querySelector(){return null;}, body:{classList:{add(){},remove(){}}} };
globalThis.localStorage = { getItem(){return null;}, setItem(){} };
globalThis.ELLA = {};
globalThis.requestAnimationFrame = () => 0;
let cap = [];
globalThis.fetch = async (url, opts) => { try { cap.push(JSON.parse(opts.body)); } catch {}
  return { ok: true, status: 200, headers: { get: () => "application/json" },
           json: async () => ({}), arrayBuffer: async () => new ArrayBuffer(0) }; };
new Function(src)();
const V = globalThis.ELLA.voice, chars = V.__chars, st = V.__cfg();
const clauses = ["Theek hai", "Kya hua?", "Wow!", "Chalo.", "theek hai…"];
const out = [];
(async () => {
for (const ch of Object.keys(chars)) {
  const cfg = { ...chars[ch], character: ch, humanise: true, autoEmotion: true,
                keys: { openai: "k" }, voiceId: "" };
  for (const feeling of Object.keys(V.__emo)) {
    for (const text of clauses) {
      for (const isLast of [true, false]) {
        const shaped = V.__shape(text, feeling, cfg, 0, isLast, isLast ? 1 : 2);
        st.provider = "openai"; st.model = "gpt-4o-mini-tts";
        cap = [];
        try { await V.__raw("openai", text, shaped, cfg); } catch {}
        const c = chars[ch];
        out.push({ ch, feeling, isLast, text, instructions: cap[0] && cap[0].instructions,
          speed: cap[0] && cap[0].speed,
          delivery: { pace: shaped.pace / c.pace,
            pitch: shaped.pitch - c.pitch * 0.5 - shaped.profile.pitch,
            intensity: shaped.intensity, breath: shaped.breath, emotion: shaped.emotion } });
      }
    }
  }
}
console.log(JSON.stringify(out));
})();
"""
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True,
                         check=True, cwd=str(root))
    rows = json.loads(out.stdout)
    assert len(rows) > 400
    diffs = []
    for row in rows:
        d = row["delivery"]
        p = tts.preset(row["ch"], tts.Delivery(pace=d["pace"], pitch=d["pitch"],
                                               intensity=d["intensity"], breath=d["breath"],
                                               emotion=d["emotion"]), row["text"])
        srv = tts.openai_instructions(p, tts.feeling_direction(p))
        if row["instructions"] != srv:
            diffs.append((row["ch"], row["feeling"], row["isLast"], row["text"],
                          row["instructions"][-90:], srv[-90:]))
        if abs(row["speed"] - p.speed) > 1e-9:
            diffs.append((row["ch"], row["feeling"], "SPEED", row["speed"], p.speed))
    assert not diffs, diffs[:6]
