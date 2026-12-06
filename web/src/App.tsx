import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { useElla } from "./useElla";
import { speak, stopSpeaking, useAudio } from "./voice";
import { Orb } from "./components/Orb";
import { TopBar } from "./components/TopBar";
import { Telemetry } from "./components/Telemetry";
import { Bento } from "./components/Bento";
import { ResearchWidget } from "./components/ResearchWidget";
import { HistoryDrawer } from "./components/HistoryDrawer";
import { CameraPanel } from "./components/CameraPanel";
import { Systems } from "./components/Systems";

export default function App() {
  const { state, conn, api, note } = useElla();
  const [historyOpen, setHistoryOpen] = useState(false);
  const [systemsOpen, setSystemsOpen] = useState(false);
  const [speech, setSpeech] = useState("");
  const level = useRef(-60);
  const mutedRef = useRef(false);
  const lastTelemetry = useRef(0);

  const onLevel = useCallback((db: number, peak: number) => {
    level.current = db;
    const now = performance.now();
    if (now - lastTelemetry.current > 250) {
      lastTelemetry.current = now;
      api.telemetry(Math.round(db), Math.round(peak), mutedRef.current);
    }
  }, [api]);

  const aud = useAudio(onLevel);
  useEffect(() => { mutedRef.current = aud.muted; }, [aud.muted]);

  useEffect(() => {
    if (state.speech && state.speech !== speech) {
      setSpeech(state.speech);
      speak(state.speech, state.style);
    }
  }, [state.speech, state.style, speech]);

  /* Barge-in: the moment a word of yours arrives, she stops mid-sentence. Talking
     over someone is the one thing no person does. */
  useEffect(() => {
    if (aud.transcript) stopSpeaking();
  }, [aud.transcript]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (e.key === "Escape") {
        if (systemsOpen) setSystemsOpen(false);
        else if (historyOpen) setHistoryOpen(false);
        else api.clearView();
      }
      if (e.key.toLowerCase() === "h") { setHistoryOpen((v) => !v); api.history(""); }
      if (e.key.toLowerCase() === "s") setSystemsOpen((v) => !v);
      if (e.key.toLowerCase() === "m") aud.toggleMute();
      if (e.key === " " && !e.repeat) { e.preventDefault(); void aud.start(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [api, aud, historyOpen, systemsOpen]);

  const layout = state.view.mode === "workspace" ? "workspace" : "idle";

  const submit = (text: string) => {
    const research = /^(research|deep dive|look up|study|find out)\b\s*(.*)$/i.exec(text);
    if (research) api.research(research[2] || text, 1);
    else api.ask(text);
  };

  return (
    <main className={`hud ${layout}`} data-testid="hud">
      <div className="grid-bg" aria-hidden />
      <div className="vignette" aria-hidden />

      <TopBar
        conn={conn}
        view={state.view}
        history={state.history}
        historyOpen={historyOpen}
        onHistory={() => { setHistoryOpen((v) => !v); api.history(""); }}
        onTest={() => api.test()}
        onClear={() => { api.clearView(); setSpeech(""); }}
        onCamera={() => api.setView({ camera: !state.view.camera })}
        onCameraSource={() => api.setView({ camera_source: state.view.camera_source === "default" ? "front" : "default" })}
        onCameraSourcePick={(camera_source) => api.setView({ camera_source })}
        onScreenPick={(screen) => api.setView({ screen })}
        onSystems={() => setSystemsOpen((v) => !v)}
        onScreens={() => api.setView({ screen: state.view.screen === "primary" ? "all" : "primary" })}
      />

      <Orb level={level.current} mode={layout} speaking={!!state.speech} style={state.style} />

      {layout === "idle" && (
        <div className="idle-hint">
          <span className="mono">{state.name} // {conn === "open" ? "ONLINE" : conn.toUpperCase()}</span>
          <span className="mono dim">space to talk · “research …” to dig</span>
        </div>
      )}

      <AnimatePresence>
        {layout === "workspace" && (
          <motion.div
            className="workspace"
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 8 }}
            transition={{ duration: 0.24, ease: "easeOut" }}
          >
            <div className="ws-head">
              <span className="mono ws-kicker">HUD // {state.title || "WORKSPACE"}</span>
              <span className="mono dim">{state.blocks.length} BLOCKS</span>
            </div>
            <Bento blocks={state.blocks} />
          </motion.div>
        )}
      </AnimatePresence>

      <div className="dock-bottom">
        <ResearchWidget job={state.job} onCancel={() => api.cancelResearch()} />
        <CameraPanel on={state.view.camera} source={state.view.camera_source} onClose={() => api.setView({ camera: false })} />
      </div>

      <Telemetry
        levelDb={aud.listening ? aud.levelDb : -60}
        peakDb={aud.listening ? aud.peakDb : -60}
        muted={aud.muted}
        listening={aud.listening}
        transcript={aud.transcript}
        supported={aud.supported}
        onTalk={() => void aud.start()}
        onMute={aud.toggleMute}
        onSubmit={submit}
        speech={state.speech}
      />

      <HistoryDrawer
        open={historyOpen}
        items={state.history}
        onClose={() => setHistoryOpen(false)}
        onSearch={(q) => api.history(q)}
        onOpen={(id) => api.openReport(id)}
        onDelete={(id) => api.deleteReport(id)}
        current={{ title: state.title, mode: state.view.mode }}
        onResume={() => { /* the live view is already on screen behind the drawer */ }}
      />

      <Systems open={systemsOpen} onClose={() => setSystemsOpen(false)} />

      <div className="notices">
        {state.notices.slice(-2).map((n) => (
          <div key={n.id} className={`notice ${n.level}`}>{n.text}</div>
        ))}
        {state.llm === false && layout === "idle" && (
          <div className="notice info">
            no brain key yet — open SYSTEMS › KEYS and paste one (Claude, OpenAI or Gemini);
            it is saved on this machine and live at once · research and tools run without it
          </div>
        )}
      </div>
      <span className="sr-only" aria-live="polite">{speech}</span>
    </main>
  );
}
