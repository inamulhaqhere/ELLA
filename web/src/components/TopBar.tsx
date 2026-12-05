import { useEffect, useMemo, useState } from "react";
import { HistoryItem, ViewState } from "../protocol";
import { setCharacter, speak, getCharacter, Character } from "../voice";

type Props = {
  conn: string;
  view: ViewState;
  historyOpen: boolean;
  onHistory: () => void;
  onTest: () => void;
  onClear: () => void;
  onCamera: () => void;
  onCameraSource: () => void;
  onScreens: () => void;
  onCameraSourcePick: (s: string) => void;
  onScreenPick: (s: string) => void;
  onSystems: () => void;
  history: HistoryItem[];
};

const SOURCES = ["default", "front", "rear", "capture-card"];
type VoicePick = Character | "auto";
const SCREENS = ["primary", "secondary", "all", "phone"];
const VOICES: VoicePick[] = ["auto", "night", "warm", "studio", "playful"];
/* One line that shows the difference between characters on the first tap. */
const SAMPLE = "I'm here, boss. Say the word and I'll handle it.";

export function TopBar(p: Props) {
  const [sourceOpen, setSourceOpen] = useState(false);
  const [screenOpen, setScreenOpen] = useState(false);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [voice, setVoice] = useState<VoicePick>(() => getCharacter());
  const pickVoice = (v: VoicePick) => {
    setCharacter(v);
    setVoice(v);
    setVoiceOpen(false);
    speak(SAMPLE, v === "auto" ? "night" : v);
  };
  const [clock, setClock] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setClock(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);
  /* Esc closes whichever picker is open, like every other overlay in the HUD. */
  useEffect(() => {
    if (!voiceOpen && !screenOpen && !sourceOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { setVoiceOpen(false); setScreenOpen(false); setSourceOpen(false); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [voiceOpen, screenOpen, sourceOpen]);
  const time = useMemo(() => clock.toTimeString().slice(0, 8), [clock]);
  const b = "top-btn";

  return (
    <header className="topbar">
      <div className="topbar-left">
        <span className={`link-dot ${p.conn === "open" ? "ok" : "bad"}`} />
        <span className="mono text-[11px] tracking-[0.28em] text-white/40">{time}</span>
      </div>
      <nav className="topbar-right">
        <button className={b} data-testid="btn-history" onClick={p.onHistory}>
          HISTORY{p.history.length ? ` · ${p.history.length}` : ""}
        </button>
        <button className={b} data-testid="btn-systems" onClick={p.onSystems}>
          SYSTEMS
        </button>
        <button className={b} data-testid="btn-test" onClick={p.onTest}>TEST</button>
        <button className={b} data-testid="btn-clear" onClick={p.onClear}>CLEAR VIEW</button>
        <div className="relative">
          <button className={b} data-testid="btn-voice" onClick={() => setVoiceOpen((v) => !v)}>
            VOICE <span className="lbl-long">· {voice.toUpperCase()}</span>
          </button>
          {voiceOpen && (
            <div className="pop">
              {VOICES.map((v) => (
                <button key={v} className={`pop-item ${voice === v ? "on" : ""}`} onClick={() => pickVoice(v)}>{v}</button>
              ))}
            </div>
          )}
        </div>
        <button className={`${b} ${p.view.camera ? "active" : ""}`} data-testid="btn-camera" onClick={p.onCamera}>
          CAMERA{p.view.camera ? " ON" : ""}
        </button>
        <div className="relative">
          <button className={b} data-testid="btn-camera-source" onClick={() => setSourceOpen((v) => !v)}>
            <span className="lbl-long">SOURCE · {p.view.camera_source.toUpperCase()}</span>
            <span className="lbl-short">SRC</span>
          </button>
          {sourceOpen && (
            <div className="pop">
              {SOURCES.map((s) => (
                <button key={s} className={`pop-item ${p.view.camera_source === s ? "on" : ""}`}
                  onClick={() => { p.onCameraSourcePick(s); setSourceOpen(false); }}>{s}</button>
              ))}
            </div>
          )}
        </div>
        <div className="relative">
          <button className={b} data-testid="btn-screens" onClick={() => setScreenOpen((v) => !v)}>
            <span className="lbl-long">SCREENS · {p.view.screen.toUpperCase()}</span>
            <span className="lbl-short">SCR</span>
          </button>
          {screenOpen && (
            <div className="pop">
              {SCREENS.map((s) => (
                <button key={s} className={`pop-item ${p.view.screen === s ? "on" : ""}`}
                  onClick={() => { p.onScreenPick(s); setScreenOpen(false); }}>{s}</button>
              ))}
            </div>
          )}
        </div>
      </nav>
    </header>
  );
}
