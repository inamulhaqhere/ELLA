import { useState } from "react";
import { Block, BarChartT, CodePayloadT, MarkdownNoteT, MediaEmbedT, MetricKpiT, NotesRailT } from "../protocol";

function Tile({ span, tone, children, title, wrapTitle }: { span: number; tone?: string; children: React.ReactNode; title?: string; wrapTitle?: boolean }) {
  return (
    <section className={`tile span-${span} tone-${tone ?? "cyan"}`}>
      {title && <div className="tile-head"><span className={`tile-title ${wrapTitle ? "wrap" : ""}`}>{title}</span></div>}
      <div className="tile-body">{children}</div>
    </section>
  );
}

function Note(n: MarkdownNoteT) {
  return (
    <Tile span={n.span} tone={n.tone} title={n.title}>
      <ul className="note-list">
        {n.body.map((line, i) => <li key={i}>{line}</li>)}
      </ul>
    </Tile>
  );
}

function Kpi(k: MetricKpiT) {
  return (
    <Tile span={k.span} tone="cyan" title={k.label}>
      <div className="kpi">
        <span className="kpi-value">{k.value}</span>
        {k.unit && <span className="kpi-unit">{k.unit}</span>}
      </div>
      {k.context && <p className="kpi-ctx">{k.context}</p>}
    </Tile>
  );
}

function Bars(c: BarChartT) {
  const max = Math.max(...c.bars.map((b) => b.value), 1);
  return (
    <Tile span={c.span} tone="cyan" title={c.title}>
      <div className="bars" role="img" aria-label={`${c.title}: ${c.bars.map((b) => `${b.label} ${b.value}`).join(", ")}`}>
        {c.bars.map((b) => (
          <div className="bar-row" key={b.label}>
            <span className="bar-label mono">{b.label}</span>
            <div className="bar-track"><div className="bar-fill" style={{ width: `${(b.value / max) * 100}%` }} /></div>
            <span className="bar-val mono">{Math.round(b.value).toLocaleString()}</span>
          </div>
        ))}
      </div>
      {(c.x_label || c.y_label) && <p className="axis mono">{c.y_label} → {c.x_label}</p>}
      {c.footnote && <p className="foot">{c.footnote}</p>}
    </Tile>
  );
}

function Code(c: CodePayloadT) {
  return (
    <Tile span={c.span} tone="cyan" title={c.title}>
      <pre className="code mono">{c.code}</pre>
      {c.caption && <p className="foot">{c.caption}</p>}
    </Tile>
  );
}

function Media(m: MediaEmbedT) {
  const [broken, setBroken] = useState(false);
  return (
    <Tile span={m.span} tone="cyan">
      {m.kind === "image" && !broken ? (
        <img className="media" src={m.url} alt={m.alt} loading="lazy" referrerPolicy="no-referrer"
             onError={() => setBroken(true)} />
      ) : m.kind === "image" ? (
        <a className="media-link mono" href={m.url} target="_blank" rel="noreferrer noopener">
          IMAGE BLOCKED · {(() => { try { return new URL(m.url).host; } catch { return "external"; } })()}
        </a>
      ) : (
        <a className="media-link mono" href={m.url} target="_blank" rel="noreferrer noopener">{m.kind.toUpperCase()} · {m.url}</a>
      )}
      <p className="media-caption">{m.title}</p>
      {m.credit && <p className="foot">{m.credit}</p>}
    </Tile>
  );
}

export function Notes({ rail }: { rail: NotesRailT }) {
  return (
    <aside className="notes-rail" data-testid="notes-rail">
      <div className="tile-head"><span className="tile-title">{rail.title}</span></div>
      <div className="notes-scroll">
        {rail.notes.map((n, i) => (
          <p key={i} className="note-line">{n}</p>
        ))}
      </div>
      {rail.sources.length > 0 && (
        <ol className="sources">
          {rail.sources.map((s) => (
            <li key={s.n}>
              <span className="src-n mono">[{s.n}]</span>{" "}
              <a href={s.url} target="_blank" rel="noreferrer noopener">{s.title}</a>
              <span className="src-d mono">{s.domain}</span>
            </li>
          ))}
        </ol>
      )}
    </aside>
  );
}

export function Bento({ blocks }: { blocks: Block[] }) {
  const cards = blocks.filter((b) => b.type !== "notes_rail") as Exclude<Block, { type: "notes_rail" }>[];
  const rail = blocks.find((b) => b.type === "notes_rail") as NotesRailT | undefined;
  return (
    <div className={`bento ${rail ? "has-rail" : ""}`} data-testid="bento">
      <div className="bento-grid">
        {cards.map((b) => {
          switch (b.type) {
            case "markdown_note": return <Note key={b.id} {...b} />;
            case "metric_kpi": return <Kpi key={b.id} {...b} />;
            case "bar_chart": return <Bars key={b.id} {...b} />;
            case "code_payload": return <Code key={b.id} {...b} />;
            case "media_embed": return <Media key={b.id} {...b} />;
            default: return null;
          }
        })}
      </div>
      {rail && <Notes rail={rail} />}
    </div>
  );
}
