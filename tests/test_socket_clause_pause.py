"""The panel's ElevenLabs socket leaves the buffered path's clause gaps.

Real ElevenLabs stream-input frames carry audio and an alignment, never a
`clause` text, so the old `msg.clause || ''` read left `prevClause` empty on
every frame: the pause between clauses never happened and every frame played
at the shared node's plain gain. The clause's character span in the sent text
is now read from `normalizedAlignment.chars`, so finishing a clause queues the
buffered `pauseAfter` for the next frame and each frame gets the buffered
clause loudness (`emotionGain * clauseGain`). `alignment` holds the characters
as sent (ours are offsets in the sent text), so it is preferred over
`normalizedAlignment`, which ElevenLabs rewrites.
"""
import json
import pathlib
import subprocess

PANEL = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"

SCRIPT = r"""
const fs = require('fs');
const src = fs.readFileSync(PANEL_PATH, 'utf8');
const sent = [];
const starts = [];
const gains = [];
let sock;
globalThis.window = globalThis;
globalThis.document = { addEventListener(){}, querySelector(){return null;}, body:{classList:{add(){},remove(){}}} };
globalThis.localStorage = { getItem(){return null;}, setItem(){} };
globalThis.ELLA = {};
globalThis.requestAnimationFrame = () => 0;
globalThis.cancelAnimationFrame = () => {};
const param = () => ({ value:0, setValueAtTime(){}, linearRampToValueAtTime(){}, setTargetAtTime(){}, cancelScheduledValues(){} });
class FakeAudioContext {
  constructor(){ this.sampleRate = 22050; this.currentTime = 0; this.destination = {}; this.state = 'running'; }
  createGain(){
    return { value:1, connect(){}, disconnect(){},
      gain: { value:1, setValueAtTime:(v, t) => gains.push([v, t]), linearRampToValueAtTime(){}, setTargetAtTime(){}, cancelScheduledValues(){} } };
  }
  createBufferSource(){
    return { buffer:null, playbackRate:param(), connect(){}, stop(){}, onended:null, start(t){ starts.push(t); } };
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
  constructor(url){ sock = this; setTimeout(() => this.onopen && this.onopen(), 0); }
  send(s){ sent.push(String(s)); }
  close(){}
};
globalThis.fetch = async () => ({ ok:true, status:200, arrayBuffer: async () => new ArrayBuffer(8), headers:{ get: () => null } });
new Function(src)();
const V = globalThis.ELLA.voice;
const cfg = { character:'warm', provider:'elevenlabs', keys:{ elevenlabs:'k' },
  humanise:true, autoEmotion:true, cache:false, bed:false, arc:true };
V.save({ ...cfg, stream:true });
V.speak('Haan. Theek hai', { ...cfg, stream:true, emotion:'sad' });
setTimeout(() => {
  const pcm = Buffer.from(new Int16Array(2205).buffer).toString('base64');
  const frame = (chars, isFinal) => JSON.stringify({
    audio: pcm, isFinal, alignment: { chars, charStartTimesMs: [], charDurationsMs: [] } });
  sock.onmessage({ data: frame(['H', 'a', 'a', 'n', '.'], false) });
  sock.onmessage({ data: frame([' ', 'T', 'h', 'e', 'e', 'k', ' ', 'h', 'a', 'i', '…'], false) });
  sock.onmessage({ data: frame([], true) });
  console.log(JSON.stringify({
    starts, gains,
    sentText: sent.slice(1).map((s) => JSON.parse(s).text).join(''),
  }));
  process.exit(0);
}, 50);
"""


def _run() -> dict:
    script = SCRIPT.replace("PANEL_PATH", json.dumps(str(PANEL)))
    out = subprocess.run(
        ["node", "-e", script],
        capture_output=True, text=True, timeout=30, check=True,
    )
    return json.loads(out.stdout)


def test_a_clause_end_queues_the_buffered_pause_before_the_next_frame():
    data = _run()
    # Frame 1 is 0.1 s of PCM at 0.04 s; frame 2 waits the 219 ms gap the
    # buffered path leaves after "Haan." in a sad reply (175 ms * 1.25).
    assert data["starts"][0] == 0.04
    assert abs((data["starts"][1] - 0.14) - 0.219) < 1e-9
    assert abs((data["starts"][2] - data["starts"][1] - 0.1)) < 1e-9


def test_each_frame_gets_the_buffered_clause_loudness():
    data = _run()
    # sad = 0.8; "Haan." = 1 - 0.03 (short); closing "Theek hai…" = 1 - 0.04
    # (not first) - 0.03 (short) - 0.1 (closing).
    frame_gains = [g for g in data["gains"] if g[1] > 0]
    assert abs(frame_gains[0][0] - 0.8 * 0.97) < 1e-9
    assert abs(frame_gains[1][0] - 0.8 * 0.83) < 1e-9
    assert abs(frame_gains[2][0] - 0.8 * 0.83) < 1e-9
    assert data["sentText"] == "Haan. Theek hai… "


def test_the_original_alignment_is_preferred_over_the_normalized_one():
    src = PANEL.read_text(encoding="utf-8")
    assert "const align = msg.alignment || msg.normalizedAlignment;" in src
