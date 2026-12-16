"""The panel's own-key MiniMax request says what the server's does.

The panel builds the MiniMax body itself (its own key) while the phone and the
server-proxied panel path go through `server/tts.py::preset` and `_apply`.
They used to differ by the character's whole height on pitch (Night sat ~2
semitones higher on the panel), by the half-to-even rounding of the clause's
swing, by the feeling's whole-semitone step on a clause with no swing, and by
the emotion picked when a whisper feeling met a model that cannot whisper
(Warm and Playful got `calm` here against `happy` on the server).
"""
import json
import pathlib
import subprocess

from server.tts import Delivery, minimax_body, preset

ROOT = pathlib.Path(__file__).resolve().parents[1]

JS = r"""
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
let captured = [];
globalThis.fetch = async (url, opts) => {
  try { captured.push({ url, body: JSON.parse(opts.body) }); } catch {}
  return { ok: true, status: 200, headers: { get: () => "application/json" },
           json: async () => ({}), arrayBuffer: async () => new ArrayBuffer(0) };
};
new Function(src)();
const V = globalThis.ELLA.voice;
const chars = V.__chars, st = V.__cfg();
const models = ["speech-02-hd", "speech-2.6-turbo", "speech-2.8-hd"];
const clauses = ["Theek hai", "Kya hua?", "Wow!", "Chalo.", "main aa rahi hoon abhi thodi der mein",
                 "Usne kaha, \"chalo.\"", "[laughs] haan theek hai [sighs]"];
const feelings = Object.keys(V.__emo);
const out = [];
(async () => {
for (const ch of Object.keys(chars)) {
  const cfg = { ...chars[ch], character: ch, humanise: true, autoEmotion: true,
                keys: { minimax: "k" }, group: "g" };
  for (const feeling of feelings) {
    for (const text of clauses) {
      for (const isLast of [true, false]) {
        const total = isLast ? 1 : 2;
        const shaped = V.__shape(text, feeling, cfg, 0, isLast, total);
        const c = chars[ch];
        const delivery = { pace: shaped.pace / c.pace,
          pitch: shaped.pitch - c.pitch * 0.5 - shaped.profile.pitch,
          intensity: shaped.intensity, breath: shaped.breath, emotion: shaped.emotion };
        for (const model of models) {
          st.provider = "minimax"; st.model = model;
          captured = [];
          try { await V.__raw("minimax", text, shaped, cfg); } catch {}
          const b = captured[0] && captured[0].body;
          out.push({ ch, feeling, isLast, model, delivery,
            panel: b && { text: b.text, speed: b.voice_setting.speed,
              pitch: b.voice_setting.pitch, emotion: b.voice_setting.emotion,
              vm: b.voice_modify || null } });
        }
      }
    }
  }
}
console.log(JSON.stringify(out));
})();
"""


def _panel_rows():
    out = subprocess.run(["node", "-e", JS], capture_output=True, text=True,
                         check=True, cwd=str(ROOT))
    return json.loads(out.stdout)


def _server_body(row):
    d = row["delivery"]
    delivery = Delivery(pace=d["pace"], pitch=d["pitch"], intensity=d["intensity"],
                        breath=d["breath"], emotion=d["emotion"])
    p = preset(row["ch"], delivery, row["panel"]["text"])
    body = minimax_body(row["panel"]["text"], p, row["model"])
    vs = body["voice_setting"]
    vm = None
    if p.softening > 0.02:
        soft = min(1.0, max(0.0, p.softening))
        vm = {"intensity": int(round(soft * 70)), "timbre": -int(round(soft * 40))}
    return {"speed": vs["speed"], "pitch": vs["pitch"], "emotion": vs["emotion"], "vm": vm}


def test_the_panel_minimax_body_is_the_servers():
    rows = _panel_rows()
    assert len(rows) > 1000
    diffs = []
    for row in rows:
        assert row["panel"] is not None, row
        srv = _server_body(row)
        pan = row["panel"]
        for key in ("speed", "pitch", "emotion", "vm"):
            a, b = pan[key], srv[key]
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                ok = abs(a - b) < 1e-9
            else:
                ok = a == b
            if not ok:
                diffs.append((row["ch"], row["feeling"], row["isLast"], row["model"], key, a, b))
    assert not diffs, diffs[:12]
