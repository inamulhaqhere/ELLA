"""The panel's ElevenLabs socket says the reply the buffered path says.

The socket renders the whole reply in one request, with one voice setting.
It used to shape the raw reply (so a softener line reached ElevenLabs without
its trailing "…", and "Haan. Theek hai" came out as "Haan. Theek hai") and to
shape the whole reply as a single closing clause. Now the text it sends is the
buffered path's per-clause humanised text, joined, and the one voice setting
is the closing clause's, shaped as the buffered path shapes that clause.
"""
import json
import pathlib
import subprocess

PANEL = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"

SCRIPT = r"""
const fs = require('fs');
const src = fs.readFileSync(PANEL_PATH, 'utf8');
const sent = [];
const bodies = [];
globalThis.window = globalThis;
globalThis.document = { addEventListener(){}, querySelector(){return null;}, body:{classList:{add(){},remove(){}}} };
globalThis.localStorage = { getItem(){return null;}, setItem(){} };
globalThis.ELLA = {};
const param = () => ({ value:0, setValueAtTime(){}, linearRampToValueAtTime(){}, setTargetAtTime(){}, cancelScheduledValues(){} });
class FakeAudioContext {
  constructor(){ this.sampleRate = 22050; this.currentTime = 0; this.destination = {}; this.state = 'running'; }
  createGain(){ return { gain: param(), connect(){}, disconnect(){} }; }
  createBufferSource(){
    const s = { buffer:null, playbackRate:param(), connect(){}, stop(){}, onended:null,
      start(){ setTimeout(() => s.onended && s.onended(), 0); } };
    return s;
  }
  createDynamicsCompressor(){ return { threshold:param(), knee:param(), ratio:param(), attack:param(), release:param(), connect(){}, disconnect(){} }; }
  createBiquadFilter(){ return { type:'', frequency:param(), gain:param(), Q:param(), connect(){}, disconnect(){} }; }
  createBuffer(ch, len, rate){ return { getChannelData: () => new Float32Array(len), length:len, duration:len/rate }; }
  createAnalyser(){ return { fftSize:512, frequencyBinCount:256, smoothingTimeConstant:0, connect(){}, getByteFrequencyData(){}, getByteTimeDomainData(){} }; }
  decodeAudioData(){ return Promise.resolve(this.createBuffer(1, 2205, 22050)); }
}
globalThis.AudioContext = FakeAudioContext;
globalThis.webkitAudioContext = FakeAudioContext;
globalThis.WebSocket = class {
  constructor(url){ this.url = url; setTimeout(() => this.onopen && this.onopen(), 0); }
  send(s){ sent.push(String(s)); }
  close(){}
};
globalThis.fetch = async (url, opts) => {
  if (opts && opts.body) bodies.push(JSON.parse(opts.body));
  return { ok:true, status:200, arrayBuffer: async () => new ArrayBuffer(8), headers:{ get: () => null } };
};
new Function(src)();
const V = globalThis.ELLA.voice;
const cfg = { character:'warm', provider:'elevenlabs', keys:{ elevenlabs:'k' },
  humanise:true, autoEmotion:true, cache:false, bed:false, arc:true };
const text = 'Haan. Theek hai';

V.save({ ...cfg, stream:true });
V.speak(text, { ...cfg, stream:true });

const done = (payload) => { console.log(JSON.stringify(payload)); process.exit(0); };
setTimeout(() => {
  const init = JSON.parse(sent[0]);
  const socketText = sent.slice(1).map((s) => JSON.parse(s).text).join('');
  const socketSettings = init.voice_settings;
  sent.length = 0;
  V.save({ ...cfg, stream:false });
  V.speak(text, { ...cfg, stream:false });
  const check = () => {
    if (!bodies.length) return setTimeout(check, 20);
    done({ socketSettings, socketText, buffered: bodies.map((b) => ({ text:b.text, vs:b.voice_settings })) });
  };
  setTimeout(check, 100);
}, 200);
"""


def _run() -> dict:
    script = SCRIPT.replace("PANEL_PATH", json.dumps(str(PANEL)))
    out = subprocess.run(
        ["node", "-e", script],
        capture_output=True, text=True, timeout=30, check=True,
    )
    return json.loads(out.stdout)


def test_the_socket_sends_the_buffered_paths_humanised_text():
    data = _run()
    buffered_text = " ".join(b["text"] for b in data["buffered"]) + " "
    assert data["buffered"][-1]["text"] == "Theek hai…"
    assert data["socketText"] == buffered_text
    assert data["socketText"] == "Haan. Theek hai… "


def test_the_socket_carries_the_closing_clauses_voice_settings():
    data = _run()
    closing = data["buffered"][-1]["vs"]
    assert data["socketSettings"] == closing
