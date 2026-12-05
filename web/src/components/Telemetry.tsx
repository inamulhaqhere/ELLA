import { useEffect, useRef, useState } from "react";

type Props = {
  levelDb: number;
  peakDb: number;
  muted: boolean;
  listening: boolean;
  transcript: string;
  supported: boolean;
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
      if (e.key === "/" && !typing) { e.preventDefault(); setTyping(true); }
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
  };

  return (
    <div className="telemetry" data-testid="telemetry">
      <div className="vu">
        <button className="vu-label mono" onClick={p.onTalk} title="tap to open the mic">
          {p.listening ? "MIC" : "TALK"}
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
          <input
            ref={input}
            className="caption-input mono"
            value={text}
            placeholder="ask ELLA, or research …"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") { submit(); setTyping(false); }
              if (e.key === "Escape") { setTyping(false); setText(""); }
            }}
            onBlur={() => setTyping(false)}
          />
        ) : (
          <button className="caption-text mono" onClick={() => setTyping(true)} data-testid="transcript">
            {p.transcript || (p.speech ? p.speech.slice(0, 44) + (p.speech.length > 44 ? "…" : "") : p.supported ? "say “ella”, or tap to type" : "type to talk — no mic here")}
          </button>
        )}
      </div>
    </div>
  );
}
