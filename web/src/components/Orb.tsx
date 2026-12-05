import { useEffect, useRef } from "react";

type Props = { level: number; mode: "idle" | "workspace"; speaking: boolean; style: string };

const CRIMSON = "255,45,85";
const MAGENTA = "255,64,160";

/** The orb: concentric rings, tick ring, reactive spectrum arcs and a core.
    Drawn on canvas; the dock animation is a CSS transform on the wrapper. */
export function Orb({ level, mode, speaking, style }: Props) {
  const ref = useRef<HTMLCanvasElement | null>(null);
  const state = useRef({ level, speaking, t: 0 });
  state.current.level = level;
  state.current.speaking = speaking;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    let raf = 0;
    let w = 0, h = 0, dpr = 1;
    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = rect.width;
      h = rect.height;
      canvas.width = Math.max(1, Math.floor(w * dpr));
      canvas.height = Math.max(1, Math.floor(h * dpr));
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const draw = (ts: number) => {
      const t = (state.current.t = ts / 1000);
      const amp = Math.max(0, Math.min(1, (state.current.level + 60) / 55));
      const pulse = state.current.speaking ? 1 + amp * 0.16 : 1 + amp * 0.07;
      const cx = w / 2, cy = h / 2;
      const R = Math.min(w, h) * 0.34 * pulse;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      // outer halo
      const halo = ctx.createRadialGradient(cx, cy, R * 0.2, cx, cy, R * 2.1);
      halo.addColorStop(0, `rgba(${CRIMSON},${0.20 + amp * 0.22})`);
      halo.addColorStop(0.45, `rgba(${MAGENTA},0.07)`);
      halo.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 2.1, 0, Math.PI * 2);
      ctx.fill();

      // tick ring
      const ticks = 120;
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(reduced ? 0 : t * 0.08);
      for (let i = 0; i < ticks; i++) {
        const a = (i / ticks) * Math.PI * 2;
        const long = i % 10 === 0;
        const r1 = R * 1.16;
        const r2 = R * (long ? 1.25 : 1.20);
        ctx.strokeStyle = `rgba(${CRIMSON},${long ? 0.75 : 0.28})`;
        ctx.lineWidth = long ? 1.2 : 0.7;
        ctx.beginPath();
        ctx.moveTo(Math.cos(a) * r1, Math.sin(a) * r1);
        ctx.lineTo(Math.cos(a) * r2, Math.sin(a) * r2);
        ctx.stroke();
      }
      ctx.restore();

      // thin guide rings
      [1.12, 0.98, 0.72].forEach((k, i) => {
        ctx.strokeStyle = `rgba(${CRIMSON},${0.18 + i * 0.05})`;
        ctx.lineWidth = 0.6;
        ctx.beginPath();
        ctx.arc(cx, cy, R * k, 0, Math.PI * 2);
        ctx.stroke();
      });

      // reactive spectrum arcs
      const bars = 96;
      for (let i = 0; i < bars; i++) {
        const a = (i / bars) * Math.PI * 2;
        const wave = Math.sin(a * 3 + t * 1.7) * 0.5 + Math.sin(a * 7 - t * 1.1) * 0.35;
        const e = Math.max(0.08, (amp * 0.9 + 0.18) * (0.6 + 0.4 * (wave + 0.5)));
        const r1 = R * 1.02;
        const r2 = R * (1.02 + e * 0.22);
        ctx.strokeStyle = i % 2 ? `rgba(${MAGENTA},0.55)` : `rgba(${CRIMSON},0.65)`;
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        ctx.arc(cx, cy, (r1 + r2) / 2, a, a + 0.045);
        ctx.stroke();
      }

      // rotating arcs
      const arcs = [
        { r: 0.86, from: 0.2, to: 1.5, dir: 1, alpha: 0.85 },
        { r: 0.86, from: 3.4, to: 4.6, dir: 1, alpha: 0.55 },
        { r: 0.58, from: 1.0, to: 2.4, dir: -1, alpha: 0.5 },
        { r: 0.58, from: 4.4, to: 5.5, dir: -1, alpha: 0.35 },
      ];
      arcs.forEach((a) => {
        const off = reduced ? 0 : t * 0.35 * a.dir;
        ctx.strokeStyle = `rgba(${CRIMSON},${a.alpha})`;
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.arc(cx, cy, R * a.r, a.from + off, a.to + off);
        ctx.stroke();
      });

      // core
      const coreR = R * (0.40 + amp * 0.09);
      const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR);
      core.addColorStop(0, "rgba(255,225,235,0.95)");
      core.addColorStop(0.25, `rgba(${CRIMSON},0.75)`);
      core.addColorStop(0.75, `rgba(${MAGENTA},0.22)`);
      core.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = core;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
      ctx.fill();

      ctx.strokeStyle = "rgba(255,255,255,0.85)";
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR * 0.62, 0, Math.PI * 2);
      ctx.stroke();

      // emblem: crossing blades, ELLA's mark
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(reduced ? 0 : t * 0.22);
      ctx.strokeStyle = "rgba(255,255,255,0.92)";
      ctx.lineWidth = 2;
      for (let k = 0; k < 3; k++) {
        ctx.rotate((Math.PI * 2) / 3);
        ctx.beginPath();
        ctx.moveTo(0, -coreR * 0.52);
        ctx.quadraticCurveTo(coreR * 0.34, -coreR * 0.1, 0, coreR * 0.12);
        ctx.quadraticCurveTo(-coreR * 0.34, -coreR * 0.1, 0, -coreR * 0.52);
        ctx.stroke();
      }
      ctx.restore();

      // scan sweep
      const sweep = (t * 0.5) % (Math.PI * 2);
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(sweep);
      const g = ctx.createLinearGradient(0, 0, R * 1.2, 0);
      g.addColorStop(0, "rgba(255,255,255,0.0)");
      g.addColorStop(1, "rgba(255,120,160,0.35)");
      ctx.strokeStyle = g;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(R * 1.2, 0);
      ctx.stroke();
      ctx.restore();

      if (!reduced) raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, [style]);

  return (
    <div className={`orb-wrap ${mode === "workspace" ? "orb-docked" : "orb-idle"}`} data-testid="orb">
      <canvas ref={ref} className="orb-canvas" />
    </div>
  );
}
