import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

type Provider = {
  id: string; label: string; kind: string; configured: boolean;
  model: string; models: string[]; key_env: string; model_env: string;
  note: string; price_in: number; price_out: number;
};

type Connector = {
  id: string; label: string; kind: string; configured: boolean;
  actions: string[]; writes: string[]; env: string; docs: string;
  last?: { ok: boolean; detail: string; ms: number } | null;
};

type ToolOut = { name: string; description: string; side_effect: boolean };

type KeySlot = {
  name: string; label: string; group: "brain" | "voice" | "connectors";
  secret: boolean; set: boolean; source: string; hint: string;
};

export function KeyEditor({ slot, onSaved }: { slot: KeySlot; onSaved: () => void }) {
  const [value, setValue] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const call = async (path: string, body: Record<string, unknown>) => {
    setBusy(true);
    setMsg("");
    try {
      const r = await fetch(path, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || `failed (${r.status})`);
      return j;
    } finally { setBusy(false); }
  };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await call("/api/keys", { name: slot.name, value });
      setMsg(value.trim() ? "saved — she can use it now" : "forgotten");
      setValue("");
      onSaved();
    } catch (err) { setMsg(String((err as Error).message || err)); }
  };

  const test = async () => {
    try {
      const j = await call("/api/keys/test", { name: slot.name });
      setMsg(String(j.detail ?? (j.ok ? "works" : "failed")));
    } catch (err) { setMsg(String((err as Error).message || err)); }
  };

  return (
    <form className="key-edit" onSubmit={save}>
      <div className="key-edit-head">
        <span className={`link-dot ${slot.set ? "ok" : "bad"}`} />
        <span>{slot.label}</span>
        <span className="mono dim">{slot.name}</span>
        <span className="key-edit-state">{slot.set ? `set${slot.source === "env" ? " · env" : ""} ${slot.hint}` : "not set"}</span>
      </div>
      <div className="key-edit-line">
        <input className="key-input" type={slot.secret ? "password" : "text"} value={value}
          aria-label={`${slot.label} value`} autoComplete="off" spellCheck={false}
          placeholder={slot.set ? "replace with a new value" : "paste here"}
          onChange={(e) => setValue(e.target.value)} />
        <button className="top-btn" type="submit" disabled={busy}>{busy ? "…" : "SAVE"}</button>
        <button className="top-btn" type="button" disabled={busy || !slot.set} onClick={() => void test()}>TEST</button>
        <button className="top-btn" type="button" disabled={busy || !slot.set}
          onClick={() => { setValue(""); void call("/api/keys", { name: slot.name, value: "" })
            .then(() => { setMsg("forgotten"); onSaved(); })
            .catch((err) => setMsg(String((err as Error).message || err))); }}>FORGET</button>
      </div>
      {msg && <p className="key-msg" role="status">{msg}</p>}
    </form>
  );
}

type Helper = {
  id: string; label: string; emoji: string; role: string; mode: string;
  max_steps: number; usd_cap: number; tools: ToolOut[];
};

type TraceStep = {
  step: number; provider?: string; thought?: string; tool?: string;
  args?: Record<string, unknown>; output?: string; error?: string;
  ms?: number; final?: boolean; blocked?: string; malformed?: string;
};

type RunResult = {
  id: string; status: string; final: string; provider: string; usd: number; ms: number;
  steps: number; trace: TraceStep[];
  pending?: { tool: string; args: Record<string, unknown>; thought: string } | null;
};

type UpgradeRecord = {
  id: string;
  goal: string;
  summary: string;
  files: string[];
  status: string;
  verified: boolean;
  verify_output: string;
  needs_restart: boolean;
  error?: string;
  created_at: number;
};

const usd = (v: number) => `$${v.toFixed(4)}`;

export function Systems({ open, onClose, onKeysChanged }: { open: boolean; onClose: () => void; onKeysChanged?: () => void }) {
  const [tab, setTab] = useState<"brain" | "key" | "connect" | "helpers" | "upgrade">("brain");
  const [loaded, setLoaded] = useState(false);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [chain, setChain] = useState<string[]>([]);
  const [spend, setSpend] = useState(0);
  const [keySlots, setKeySlots] = useState<KeySlot[]>([]);
  const [keyReady, setKeyReady] = useState<Record<string, boolean>>({});
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const [helpers, setHelpers] = useState<Helper[]>([]);
  const [upgrades, setUpgrades] = useState<UpgradeRecord[]>([]);
  const [upgradeGoal, setUpgradeGoal] = useState("");
  const [upgradeMsg, setUpgradeMsg] = useState("");
  const [busy, setBusy] = useState("");
  const [result, setResult] = useState<Record<string, string>>({});
  const [agent, setAgent] = useState("researcher");
  const [task, setTask] = useState("");
  const [run, setRun] = useState<RunResult | null>(null);
  const [meet, setMeet] = useState({ title: "ELLA meeting", start: "", minutes: 30 });
  const [meetLink, setMeetLink] = useState("");

  const load = useCallback(async () => {
    try {
      const [p, c, a, k, u] = await Promise.all([
        fetch("/api/providers").then((r) => r.json()),
        fetch("/api/connectors").then((r) => r.json()),
        fetch("/api/agents").then((r) => r.json()),
        fetch("/api/keys").then((r) => r.json()).catch(() => ({ slots: [], ready: {} })),
        fetch("/api/upgrade/history").then((r) => r.json()).catch(() => ({ upgrades: [] })),
      ]);
      setProviders(p.providers ?? []);
      setChain(p.chain ?? []);
      setSpend(p.usd_all ?? 0);
      setConnectors(c.connectors ?? []);
      setHelpers(a.agents ?? []);
      setKeySlots(k.slots ?? []);
      setKeyReady(k.ready ?? {});
      setUpgrades(u.upgrades ?? []);
      setLoaded(true);
    } catch {
      setLoaded(true);
      setResult((r) => ({ ...r, _: "backend unreachable — restart the dev server" }));
    }
  }, []);

  const handleSaved = useCallback(() => {
    void load();
    onKeysChanged?.();
  }, [load, onKeysChanged]);

  useEffect(() => { if (open) void load(); }, [open, load]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const testProvider = async (id: string) => {
    setBusy(id);
    try {
      const r = await fetch("/api/providers/test", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ id }),
      });
      const j = await r.json();
      setResult((prev) => ({
        ...prev, [id]: r.ok
          ? `${j.text || "no text"} · ${j.provider}/${j.model} · ${j.ms} ms · ${usd(j.usd ?? 0)}`
          : (j.detail || "not configured"),
      }));
    } catch (e) {
      setResult((prev) => ({ ...prev, [id]: String(e) }));
    } finally { setBusy(""); }
  };

  const testConnector = async (id: string) => {
    setBusy(id);
    try {
      const r = await fetch(`/api/connectors/${id}/test`, { method: "POST" });
      const j = await r.json();
      setResult((prev) => ({ ...prev, [id]: `${j.ok ? "ok" : "failed"} · ${j.detail} · ${j.ms} ms` }));
      void load();
    } catch (e) {
      setResult((prev) => ({ ...prev, [id]: String(e) }));
    } finally { setBusy(""); }
  };

  const createMeet = async () => {
    setBusy("meet-create");
    setMeetLink("");
    try {
      const r = await fetch("/api/connectors/meet/call", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ action: "create_meet", args: meet }),
      });
      const j = await r.json();
      if (j.ok && j.link) setMeetLink(j.link);
      else setResult((p) => ({ ...p, meet: j.detail || "no link returned" }));
    } catch (e) {
      setResult((p) => ({ ...p, meet: String(e) }));
    } finally { setBusy(""); }
  };

  const runHelper = async (approve = false) => {
    if (!task.trim()) return;
    setBusy("agent");
    setRun(null);
    try {
      const r = await fetch("/api/agents/run", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ agent, task, approve }),
      });
      setRun(await r.json());
    } catch (e) {
      setResult((p) => ({ ...p, agent: String(e) }));
    } finally { setBusy(""); }
  };

  const activeHelper = useMemo(() => helpers.find((h) => h.id === agent), [helpers, agent]);
  const slotFor = (name: string) => keySlots.find((s) => s.name === name);

  if (!open) return null;

  return (
    <div className="drawer-backdrop" data-testid="systems">
      <section className="drawer systems" role="dialog" aria-label="Systems">
        <div className="drawer-head">
          <div className="flex items-center gap-2">
            <span className="mono text-[11px] tracking-[0.28em] text-white/70">SYSTEMS</span>
            <span className="mono text-[10px] text-white/35">
              {!loaded ? "CHECKING BRAIN…" : chain.length ? `CHAIN · ${chain.join(" → ")}` : "NO BRAIN KEY SET"}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <span className="mono text-[10px] text-white/40">SPEND {usd(spend)}</span>
            <a
              className="top-btn"
              href="/api/installer/windows"
              download="ELLA-Windows-Installer.zip"
              title="Download standalone Windows package with INSTALL.bat"
            >
              WINDOWS .ZIP
            </a>
            <button className="top-btn" onClick={onClose} data-testid="systems-close">CLOSE</button>
          </div>
        </div>

        <div className="sys-tabs">
          {(["brain", "key", "connect", "helpers", "upgrade"] as const).map((t) => (
            <button key={t} className={`sys-tab ${tab === t ? "on" : ""}`} data-testid={`tab-${t}`}
              onClick={() => setTab(t)}>
              {t === "brain" ? "BRAIN" : t === "key" ? "KEYS" : t === "connect" ? "CONNECTORS" : t === "helpers" ? "HELPERS" : "SELF-UPGRADE"}
            </button>
          ))}
        </div>

        {tab === "key" && (
          <div className="sys-keys" data-testid="key-editor">
            <p className="sys-note">
              Keys typed here are saved on this machine (var/keys.json) and are live at
              once — no restart. One brain key is enough; voice and connectors take
              whichever account you actually have.
            </p>
            {(["brain", "voice", "connectors"] as const).map((group) => {
              const slots = keySlots.filter((s) => s.group === group);
              if (!slots.length) return null;
              return (
                <section key={group} className="sys-key-group">
                  <header className="sys-key-head">
                    <strong>{group.toUpperCase()}</strong>
                    <span className={`link-dot ${keyReady[group] ? "ok" : "bad"}`} />
                    <span className="mono dim">{keyReady[group] ? "ready" : "needs a key"}</span>
                  </header>
                  {slots.map((s) => <KeyEditor key={s.name} slot={s} onSaved={handleSaved} />)}
                </section>
              );
            })}
            {!keySlots.length && <p className="sys-note">The server did not return a key list — is it running?</p>}
          </div>
        )}

        {tab === "brain" && (
          <div className="sys-grid">
            {providers.map((p) => (
              <article key={p.id} className="sys-card" data-testid={`provider-${p.id}`}>
                <header>
                  <span className={`link-dot ${p.configured ? "ok" : "bad"}`} />
                  <strong>{p.label}</strong>
                  <span className="mono dim">{p.kind}</span>
                </header>
                <p className="sys-line mono">{p.model}</p>
                <p className="sys-note">{p.note || `${p.price_in}/${p.price_out} per 1M tokens`}</p>
                <p className="sys-line mono dim">key: {p.key_env}</p>
                {slotFor(p.key_env) && <KeyEditor slot={slotFor(p.key_env)!} onSaved={handleSaved} />}
                <div className="sys-actions">
                  <button className="top-btn" disabled={!p.configured || busy === p.id}
                    onClick={() => void testProvider(p.id)} data-testid={`test-${p.id}`}>
                    {busy === p.id ? "…" : "TEST"}
                  </button>
                  {result[p.id] && <span className="sys-result">{result[p.id]}</span>}
                </div>
              </article>
            ))}
          </div>
        )}

        {tab === "connect" && (
          <div className="sys-grid">
            {connectors.map((c) => (
              <article key={c.id} className="sys-card" data-testid={`connector-${c.id}`}>
                <header>
                  <span className={`link-dot ${c.configured ? "ok" : "bad"}`} />
                  <strong>{c.label}</strong>
                  <span className="mono dim">{c.actions.join(" · ")}</span>
                </header>
                <p className="sys-line mono dim">credential: {c.env}</p>
                {slotFor(c.env) && <KeyEditor slot={slotFor(c.env)!} onSaved={handleSaved} />}
                {c.last && (
                  <p className={`sys-line mono ${c.last.ok ? "ok-text" : "bad-text"}`}>
                    last: {c.last.detail}
                  </p>
                )}
                <div className="sys-actions">
                  <button className="top-btn" disabled={!c.configured || busy === c.id}
                    onClick={() => void testConnector(c.id)} data-testid={`test-connector-${c.id}`}>
                    {busy === c.id ? "…" : "TEST"}
                  </button>
                  <a className="sys-link mono" href={c.docs} target="_blank" rel="noreferrer">docs</a>
                  {result[c.id] && <span className="sys-result">{result[c.id]}</span>}
                </div>
                {c.id === "meet" && (
                  <div className="sys-meet">
                    <input className="drawer-search" value={meet.title} aria-label="meeting title"
                      onChange={(e) => setMeet({ ...meet, title: e.target.value })} />
                    <input className="drawer-search" value={meet.start} aria-label="start time"
                      placeholder="2026-12-05T10:00:00Z"
                      onChange={(e) => setMeet({ ...meet, start: e.target.value })} />
                    <button className="top-btn" disabled={!c.configured || busy === "meet-create"}
                      onClick={() => void createMeet()} data-testid="meet-create">
                      {busy === "meet-create" ? "CREATING…" : "CREATE LINK"}
                    </button>
                    {meetLink && <a className="sys-link" href={meetLink} target="_blank" rel="noreferrer">{meetLink}</a>}
                    {result.meet && <span className="sys-result">{result.meet}</span>}
                  </div>
                )}
              </article>
            ))}
          </div>
        )}

        {tab === "helpers" && (
          <div className="sys-helpers">
            <div className="sys-helper-list">
              {helpers.map((h) => (
                <button key={h.id} className={`sys-helper ${agent === h.id ? "on" : ""}`}
                  onClick={() => setAgent(h.id)} data-testid={`helper-${h.id}`}>
                  <strong>{h.label}</strong>
                  <span className="mono dim">{h.mode} · {h.max_steps} steps · cap {usd(h.usd_cap)}</span>
                  <span className="sys-note">{h.role}</span>
                </button>
              ))}
            </div>
            <div className="sys-helper-run">
              <textarea className="drawer-search sys-task" value={task} aria-label="task"
                placeholder={`Give ${activeHelper?.label ?? "the helper"} a job…`}
                onChange={(e) => setTask(e.target.value)} />
              <div className="sys-actions">
                <button className="top-btn" disabled={busy === "agent" || !task.trim()}
                  onClick={() => void runHelper(false)} data-testid="helper-run">
                  {busy === "agent" ? "WORKING…" : "RUN"}
                </button>
                <span className="mono dim">
                  {activeHelper?.tools.map((t) => t.name).join(" · ")}
                </span>
              </div>
              {result.agent && <p className="sys-result">{result.agent}</p>}
              {run && (
                <div className="sys-trace" data-testid="trace">
                  <p className="mono dim">
                    {run.status.toUpperCase()} · {run.provider || "no model"} · {run.steps} steps · {usd(run.usd)} · {run.ms} ms
                  </p>
                  {run.trace.map((s) => (
                    <div key={s.step} className="sys-step">
                      <span className="mono dim">#{s.step}</span>
                      {s.thought && <span>{s.thought}</span>}
                      {s.tool && <span className="mono ok-text">{s.tool}({JSON.stringify(s.args ?? {})})</span>}
                      {s.blocked && <span className="mono bad-text">{s.blocked}</span>}
                      {s.error && <span className="mono bad-text">{s.error}</span>}
                      {s.output && <pre className="sys-out">{s.output.slice(0, 700)}</pre>}
                      {s.malformed && <pre className="sys-out bad-text">{s.malformed}</pre>}
                    </div>
                  ))}
                  {run.pending && (
                    <div className="sys-approve">
                      <p>Wants to run <code>{run.pending.tool}</code>. This changes something outside ELLA.</p>
                      <button className="top-btn" onClick={() => void runHelper(true)} data-testid="helper-approve">
                        APPROVE &amp; RERUN
                      </button>
                    </div>
                  )}
                  <p className="sys-final">{run.final}</p>
                </div>
              )}
            </div>
          </div>
        )}

        {tab === "upgrade" && (
          <div className="sys-keys" data-testid="upgrade-panel">
            <p className="sys-note">
              Ask ELLA to upgrade her own codebase (or speak &ldquo;self upgrade &hellip;&rdquo;).
              Every change automatically backs up originals, runs TypeScript verification across client &amp; server,
              and auto-reverts if anything breaks.
            </p>
            <textarea
              className="drawer-search sys-task"
              value={upgradeGoal}
              aria-label="self upgrade goal"
              placeholder="e.g. Add a quick shortcut command for daily briefing, or enhance ELLA's greeting style…"
              onChange={(e) => setUpgradeGoal(e.target.value)}
            />
            <div className="sys-actions">
              <button
                className="top-btn"
                disabled={busy === "upgrade" || !upgradeGoal.trim()}
                data-testid="upgrade-run"
                onClick={async () => {
                  setBusy("upgrade");
                  setUpgradeMsg("Inspecting codebase, writing verified patch & running tsc check…");
                  try {
                    const r = await fetch("/api/upgrade/run", {
                      method: "POST",
                      headers: { "content-type": "application/json" },
                      body: JSON.stringify({ goal: upgradeGoal }),
                    });
                    const j = await r.json();
                    const u = j.upgrade as UpgradeRecord | undefined;
                    if (u) {
                      setUpgradeMsg(
                        u.status === "applied"
                          ? `Applied ${u.id} (${u.files.join(", ")}) · ${u.verify_output}${u.needs_restart ? " · restart server or reload for changes" : " · reload browser to apply UI"}`
                          : `Rolled back ${u.id}: ${u.error || u.verify_output}`
                      );
                      if (u.status === "applied") setUpgradeGoal("");
                      void load();
                    } else {
                      setUpgradeMsg(j.detail || "Upgrade failed");
                    }
                  } catch (err) {
                    setUpgradeMsg(String(err));
                  } finally {
                    setBusy("");
                  }
                }}
              >
                {busy === "upgrade" ? "UPGRADING…" : "UPGRADE & VERIFY"}
              </button>
              {upgradeMsg && <span className="sys-result">{upgradeMsg}</span>}
            </div>

            {upgrades.length > 0 && (
              <div className="sys-trace">
                {upgrades.map((u) => (
                  <div key={u.id} className="sys-card">
                    <header>
                      <span className={`link-dot ${u.status === "applied" ? "ok" : "bad"}`} />
                      <strong>{u.id}</strong>
                      <span className="mono dim">{u.status.toUpperCase()}</span>
                    </header>
                    <p className="sys-line">{u.goal}</p>
                    <p className="sys-note">{u.summary}</p>
                    <p className="sys-line mono dim">files: {u.files.join(", ") || "none"} · {u.verify_output}</p>
                    {u.status === "applied" && (
                      <div className="sys-actions">
                        <button
                          className="top-btn"
                          disabled={busy === u.id}
                          onClick={async () => {
                            setBusy(u.id);
                            try {
                              const r = await fetch("/api/upgrade/revert", {
                                method: "POST",
                                headers: { "content-type": "application/json" },
                                body: JSON.stringify({ id: u.id }),
                              });
                              const j = await r.json();
                              setUpgradeMsg(j.detail || "Reverted");
                              void load();
                            } finally {
                              setBusy("");
                            }
                          }}
                        >
                          {busy === u.id ? "REVERTING…" : "ROLLBACK"}
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
