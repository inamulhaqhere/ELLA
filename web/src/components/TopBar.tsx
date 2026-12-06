import { useEffect, useMemo, useState } from "react";
import { HistoryItem, ViewState } from "../protocol";
import { setCharacter, speak, getCharacter, getVoiceChoice, setVoiceChoice, unlockAudio, resetServerVoice, Character } from "../voice";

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
  webMode: "auto" | "always" | "off";
  onWebMode: () => void;
  history: HistoryItem[];
};

const SOURCES = ["default", "front", "rear", "capture-card"];
type VoicePick = Character | "auto";
type VoiceCatalogItem = { id: string; name: string; provider: string; note: string; configured: boolean };
const SCREENS = ["primary", "secondary", "all", "phone"];
const VOICES: VoicePick[] = ["auto", "night", "warm", "studio", "playful"];
/* One line that shows the difference between characters on the first tap. */
const SAMPLE = "I'm here, boss. Say the word and I'll handle it.";

export function TopBar(p: Props) {
  const [sourceOpen, setSourceOpen] = useState(false);
  const [screenOpen, setScreenOpen] = useState(false);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [voice, setVoice] = useState<VoicePick>(() => getCharacter());
  const [humanChoice, setHumanChoice] = useState(() => getVoiceChoice());
  const [humanVoices, setHumanVoices] = useState<VoiceCatalogItem[]>([]);

  useEffect(() => {
    if (!voiceOpen) return;
    fetch("/api/tts/voices")
      .then((r) => r.json())
      .then((d) => { if (Array.isArray(d.voices)) setHumanVoices(d.voices); })
      .catch(() => {});
  }, [voiceOpen]);

  const pickVoice = (v: VoicePick) => {
    unlockAudio();
    resetServerVoice();
    setCharacter(v);
    setVoice(v);
    setVoiceOpen(false);
    void speak(SAMPLE, v === "auto" ? "night" : v);
  };

  const pickHumanVoice = (provider: string, id: string) => {
    unlockAudio();
    resetServerVoice();
    setVoiceChoice(provider, id, !provider && !id);
    setHumanChoice({ provider, voice: id });
    void fetch("/api/keys", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ name: "ELLA_TTS_PROVIDER", value: provider }),
    }).catch(() => {});
    if (provider === "elevenlabs" && id) {
      void fetch("/api/keys", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name: "ELLA_ELEVEN_VOICE", value: id }),
      }).catch(() => {});
    } else if (provider === "gemini" && id) {
      void fetch("/api/keys", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name: "ELLA_GEMINI_VOICE", value: id }),
      }).catch(() => {});
    }
    setVoiceOpen(false);
    void speak(SAMPLE, voice === "auto" ? "night" : voice);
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
  const activeVoiceName = humanVoices.find((v) => v.provider === humanChoice.provider && v.id === humanChoice.voice)?.name
    ?? (humanChoice.voice === "cgSgspJ2msm6clMCkdW9" ? "Jessica" : undefined)
    ?? (humanChoice.provider === "gemini" && humanChoice.voice ? humanChoice.voice : undefined);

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
        <a
          className={b}
          href="/api/installer/windows"
          download="ELLA-Windows-Installer.zip"
          data-testid="btn-win-installer"
          title="Download Windows local installer (ELLA-Windows-Installer.zip)"
        >
          WIN <span className="lbl-long">· INSTALLER</span>
        </a>
        <button
          className={`${b} ${p.webMode === "always" ? "active" : ""}`}
          data-testid="btn-web"
          onClick={p.onWebMode}
          title="Live internet access: AUTO searches for current facts/news/prices, ON searches every turn, OFF disables live web"
        >
          WEB <span className="lbl-long">· {p.webMode === "always" ? "ON" : p.webMode.toUpperCase()}</span>
        </button>
        <button className={b} data-testid="btn-test" onClick={p.onTest}>TEST</button>
        <button className={b} data-testid="btn-clear" onClick={p.onClear}>CLEAR VIEW</button>
        <div className="relative">
          <button className={b} data-testid="btn-voice" onClick={() => setVoiceOpen((v) => !v)}>
            VOICE <span className="lbl-long">· {(activeVoiceName || voice).toUpperCase()}</span>
          </button>
          {voiceOpen && (
            <div className="pop pop-voice">
              <div className="pop-head">DELIVERY</div>
              {VOICES.map((v) => (
                <button key={v} className={`pop-item ${voice === v ? "on" : ""}`} onClick={() => pickVoice(v)}>{v}</button>
              ))}
              <div className="pop-head">HUMAN VOICE</div>
              <button
                className={`pop-item ${!humanChoice.provider ? "on" : ""}`}
                onClick={() => pickHumanVoice("", "")}
              >
                auto (best ready)
              </button>
              {(["elevenlabs", "gemini", "openai"] as const).map((prov) => {
                const list = humanVoices.filter((item) => item.provider === prov);
                if (!list.length) return null;
                const heading = prov === "elevenlabs" ? "ELEVENLABS" : prov === "gemini" ? "GOOGLE AI STUDIO (GEMINI)" : "OPENAI";
                return (
                  <div key={prov}>
                    <div className="pop-head">
                      {heading}{!list[0].configured ? " · ADD KEY IN SYSTEMS" : ""}
                    </div>
                    {list.map((item) => {
                      const active = humanChoice.provider === item.provider && humanChoice.voice === item.id;
                      return (
                        <button
                          key={`${item.provider}:${item.id}`}
                          className={`pop-item ${active ? "on" : ""} ${!item.configured ? "dimmed" : ""}`}
                          onClick={() => pickHumanVoice(item.provider, item.id)}
                          title={item.note}
                        >
                          <span>{item.name}</span>
                          {item.note && <span className="pop-sub">{item.note}</span>}
                        </button>
                      );
                    })}
                  </div>
                );
              })}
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
