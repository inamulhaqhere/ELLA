import { useEffect, useState } from "react";
import { HistoryItem } from "../protocol";

type Props = {
  open: boolean;
  items: HistoryItem[];
  onClose: () => void;
  onSearch: (q: string) => void;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
  /** The session you are in right now; the drawer can always jump back to it. */
  current: { title: string; mode: string };
  onResume: () => void;
};

const when = (ts: number) => {
  const d = new Date(ts * 1000);
  const today = new Date();
  const same = d.toDateString() === today.toDateString();
  return same ? d.toTimeString().slice(0, 5) : `${d.getDate()}/${d.getMonth() + 1}`;
};

export function HistoryDrawer(p: Props) {
  const [q, setQ] = useState("");
  useEffect(() => { if (p.open) p.onSearch(""); /* refresh on open */ }, [p.open]);

  if (!p.open) return null;
  return (
    <div className="drawer-backdrop" onClick={p.onClose}>
      <aside className="drawer" onClick={(e) => e.stopPropagation()} data-testid="history-drawer">
        <header className="drawer-head">
          <span className="mono text-[10px] tracking-[0.3em] text-white/45">LIBRARY // REPORTS</span>
          <button className="rc-cancel" onClick={p.onClose}>ESC</button>
        </header>
        <input
          className="drawer-search mono"
          placeholder="search topic…"
          value={q}
          onChange={(e) => { setQ(e.target.value); p.onSearch(e.target.value); }}
        />
        <div className="drawer-list">
          <div className="drawer-item">
            <button className="drawer-open" onClick={() => { p.onResume(); p.onClose(); }}>
              <span className="di-topic">{p.current.title || "This session"}</span>
              <span className="di-meta mono">live · {p.current.mode.toUpperCase()}</span>
            </button>
          </div>
          {p.items.length === 0 && <p className="foot">Nothing saved yet. Ask for research and it lands here.</p>}
          {p.items.map((it) => (
            <div key={it.id} className="drawer-item">
              <button className="drawer-open" onClick={() => { p.onOpen(it.id); p.onClose(); }}>
                <span className="di-topic">{it.topic}</span>
                <span className="di-meta mono">{when(it.updated_at)} · {it.status.toUpperCase()}</span>
              </button>
              <button className="di-del" title="discard" onClick={() => p.onDelete(it.id)}>×</button>
            </div>
          ))}
        </div>
      </aside>
    </div>
  );
}
