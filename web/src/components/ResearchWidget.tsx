import { useEffect, useState } from "react";
import { ResearchJob } from "../protocol";

const LABEL: Record<ResearchJob["status"], string> = {
  queued: "QUEUED", searching: "SEARCHING", reading: "READING",
  synthesizing: "SYNTHESIZING", done: "DONE", failed: "FAILED", cancelled: "CANCELLED",
};

export function ResearchWidget({ job, onCancel }: { job: ResearchJob | null; onCancel: () => void }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!job || job.status === "done" || job.status === "failed") return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [job?.job_id, job?.status]);

  if (!job) return null;
  const live = job.status !== "done" && job.status !== "failed" && job.status !== "cancelled";
  const elapsed = Math.max(0, Math.floor(((live ? now : job.started_at * 1000 + job.elapsed_ms) - job.started_at * 1000) / 1000));
  const mm = String(Math.floor(elapsed / 60)).padStart(2, "0");
  const ss = String(elapsed % 60).padStart(2, "0");
  const segments = 24;
  const filled = Math.round(job.progress * segments);

  return (
    <section className={`research ${live ? "live" : job.status}`} data-testid="research-widget">
      <header className="research-head">
        <span className="mono rc-label">{live ? "RESEARCH // ACTIVE" : `RESEARCH // ${LABEL[job.status]}`}</span>
        <span className="mono rc-timer" data-testid="research-timer">{mm}:{ss}</span>
      </header>
      <h2 className="research-topic">{job.topic}</h2>
      <p className="research-detail mono">
        {LABEL[job.status]}{job.detail ? ` — ${job.detail}` : ""}
        {live && <span className="caret" />}
      </p>
      <div
        className="seg-bar"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(job.progress * 100)}
        aria-label="research progress"
      >
        {Array.from({ length: segments }).map((_, i) => (
          <span key={i} className={`seg ${i < filled ? "on" : ""}`} />
        ))}
      </div>
      <footer className="research-foot mono">
        <span>BLOCKS {String(job.blocks).padStart(2, "0")}</span>
        <span>SOURCES {String(job.sources).padStart(2, "0")}</span>
        <span className="dim">JOB {job.job_id} · V{job.version}</span>
        {live && <button className="rc-cancel" onClick={onCancel}>CANCEL</button>}
      </footer>
    </section>
  );
}
