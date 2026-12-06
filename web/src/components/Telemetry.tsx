import { useEffect, useRef, useState } from "react";

type Props = {
  levelDb: number;
  peakDb: number;
  muted: boolean;
  listening: boolean;
  transcribing?: boolean;
  speaking?: boolean;
  thinking?: boolean;
  transcript: string;
  supported: boolean;
  error?: string;
  onTalk: () => void;
  onMute: () => void;
  onSubmit: (text: string) => void;
  speech: string;
};

const BARS = 22;

export function Telemetry(p: Props) {
  const [typing, setTyping] = useState(false);
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement | null>(null);
  const norm = Math.max(0, Math.min(1, (p.levelDb + 60) / 55));
  const lit = Math.round(norm * BARS);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // `/` opens the caption bar — but never while the owner is typing in
      // another field (Systems search, task box, key input): stealing focus
      // mid-word is what made the old build feel like it ate keystrokes.
      const t = e.target as HTMLElement | null;
      const inField = !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable);
      if (e.key === "/" && !typing && !inField) { e.preventDefault(); setTyping(true); }
      if (e.key === "Escape") { setTyping(false); setText(""); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [typing]);

  useEffect(() => { if (typing) input.current?.focus(); }, [typing]);

  const submit = () => {
    const t = text.trim();
    if (!t) return;
    p.onSubmit(t);
    setText("");
    // stay open: closing here dropped focus to <body>, so the next space
    // press opened the mic instead of typing the next word
    input.current?.focus();
  };

  return (
    <div className="telemetry" data-testid="telemetry">
      <div className="vu">
        <button className={`vu-label mono ${p.listening ? "active" : ""}`} onClick={p.onTalk} title={p.listening ? "tap to stop mic" : "tap to open mic"}>
          {p.listening ? "MIC ON" : "TALK"}
        </button>
        <div className="vu-bars" aria-hidden>
          {Array.from({ length: BARS }).map((_, i) => (
            <span key={i} className={`vu-seg ${i < lit ? "on" : ""}`} style={{ opacity: i < lit ? 0.35 + (i / BARS) * 0.65 : 0.12 }} />
          ))}
        </div>
        <span className="mono vu-num" data-testid="lvl">
          LVL {p.levelDb.toFixed(0)}<span className="dim"> dB</span>
        </span>
        <span className="mono vu-num pk">
          PK {p.peakDb.toFixed(0)}<span className="dim"> dB</span>
        </span>
        <button className={`vu-mute mono ${p.muted ? "muted" : ""}`} onClick={p.onMute} data-testid="btn-mute">
          {p.muted ? "MUTED" : "MUTE"}
        </button>
      </div>

      <div className="caption-row">
        <span className="prompt mono">›_</span>
        {typing ? (
          <>
            <input
              ref={input}
              className="caption-input mono"
              value={text}
              placeholder={p.thinking ? "thinking…" : "ask ELLA, or research …"}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") { e.preventDefault(); submit(); }
                if (e.key === "Escape") { setTyping(false); setText(""); }
              }}
            />
            {(p.thinking || p.transcribing || p.error) && (
              <span className="mono text-[10px] text-white/60">
                {p.error || (p.transcribing ? "STT…" : "THINKING…")}
              </span>
            )}
            <button className="top-btn mono" type="button" onClick={submit} aria-label="send message">SEND</button>
            <button className="caption-close mono" onClick={() => { setTyping(false); setText(""); }}
              aria-label="close the message box" title="close">×</button>
          </>
        ) : (
          <button className="caption-text mono" onClick={() => setTyping(true)} data-testid="transcript">
            {p.transcript || p.error || (p.transcribing ? "transcribing speech…" : p.thinking ? "thinking…" : p.speaking ? "speaking… (interrupt anytime)" : p.listening ? "listening — speak now…" : p.supported ? "tap TALK or press space to talk · tap here to type" : "type to talk — no mic here")}
          </button>
        )}
      </div>

      {/* her last answer, readable whether typing or talking */}
      {p.speech && (
        <p className="caption-answer mono" data-testid="answer">{p.speech}</p>
      )}
    </div>
  );
}
