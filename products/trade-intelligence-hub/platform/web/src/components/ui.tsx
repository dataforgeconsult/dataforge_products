import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api } from "../lib/api";

// ------------------------------------------------------------------ toast
const ToastCtx = createContext<(msg: string, bad?: boolean) => void>(() => {});
export function ToastHost({ children }: { children: React.ReactNode }) {
  const [t, setT] = useState<{ msg: string; bad?: boolean } | null>(null);
  const timer = useRef<number>();
  const show = useCallback((msg: string, bad?: boolean) => {
    setT({ msg, bad });
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setT(null), bad ? 6000 : 3200);
  }, []);
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {t && <div className={`toast ${t.bad ? "bad" : ""}`} role="status">{t.msg}</div>}
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);

// ------------------------------------------------------------------ data hooks
export function useApi<T = any>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!!path);
  const load = useCallback(async () => {
    if (!path) return;
    setLoading(true);
    try {
      setData(await api.get<T>(path));
      setError(null);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => { load(); }, [load]);
  return { data, error, loading, reload: load, setData };
}

export function useAction() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = useCallback(async <T,>(fn: () => Promise<T>, okMsg?: string): Promise<T | undefined> => {
    setBusy(true);
    try {
      const r = await fn();
      if (okMsg) toast(okMsg);
      return r;
    } catch (e: any) {
      toast(e.message || "Something went wrong", true);
      return undefined;
    } finally {
      setBusy(false);
    }
  }, [toast]);
  return { busy, run };
}

// ------------------------------------------------------------------ primitives
export function Field({ label, hint, children }: { label: string; hint?: React.ReactNode; children: React.ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}

export function Panel({ title, actions, children, flush, className }: { title?: React.ReactNode; actions?: React.ReactNode; children: React.ReactNode; flush?: boolean; className?: string }) {
  return (
    <section className={`panel ${className || ""}`}>
      {(title || actions) && (
        <div className="ph">
          {typeof title === "string" ? <h3>{title}</h3> : title}
          {actions && <div className="row">{actions}</div>}
        </div>
      )}
      <div className={`pb ${flush ? "flush" : ""}`}>{children}</div>
    </section>
  );
}

export function Figures({ items }: { items: { v: React.ReactNode; l: string; flag?: boolean }[] }) {
  return (
    <div className="figures">
      {items.map((x, i) => (
        <div key={i} className={`figure ${x.flag ? "flag" : ""}`}>
          <div className="v">{x.v}</div>
          <div className="l">{x.l}</div>
        </div>
      ))}
    </div>
  );
}

export function Tag({ children, tone }: { children: React.ReactNode; tone?: "green" | "yellow" | "red" | "blue" | "plum" }) {
  return <span className={`tag ${tone || ""}`}>{children}</span>;
}

const STATUS_TONE: Record<string, "green" | "yellow" | "red" | "blue" | "plum" | undefined> = {
  confirmed: "red", under_review: "yellow", unreviewed: "yellow", acknowledged: "blue", assented: "green", passed: "green", withdrawn: undefined, triage: "yellow", investigating: "blue", referred: "plum", received: "blue", stalled: "red", abandoned: "red", ongoing: "blue", upheld: "red",
  active: "green", verified: "green", anchored: "green", occupied: "green", resolved: "green", closed: "green", completed: "green", succeeded: "green",
  low: "green", paid: "green", allow: "green", merged: "green", trialing: "blue", pending: "yellow", medium: "yellow", suspected_vacant: "yellow",
  in_progress: "blue", dispatched: "blue", open: "yellow", mask: "yellow", review: "yellow", disputed: "red", tampered: "red", vacant: "red",
  high: "red", failed: "red", past_due: "red", cancelled: "red", revoked: "red", deny: "red", suspended: "red", new: "blue", rejected: "red",
  P1: "red", P2: "yellow", P3: "blue", P4: undefined, unknown: undefined, pending_sales: "yellow", queued: "blue", running: "blue",
};
export function Status({ s }: { s: string | null | undefined }) {
  if (!s) return <span className="muted">–</span>;
  return <Tag tone={STATUS_TONE[s]}>{s.replace(/_/g, " ")}</Tag>;
}

export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: React.ReactNode; footer?: React.ReactNode; wide?: boolean }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
        <header>
          <h3>{title}</h3>
          <button className="x" onClick={onClose} aria-label="Close">×</button>
        </header>
        <div className="mb">{children}</div>
        {footer && <footer>{footer}</footer>}
      </div>
    </div>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { id: T; label: string }[]; value: T; onChange: (v: T) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.id} role="tab" aria-selected={value === t.id} onClick={() => onChange(t.id)}>{t.label}</button>
      ))}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return <div className="empty"><b>{title}</b>{children}</div>;
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return <div className="skeleton"><span className="spinner" /> <span style={{ marginLeft: 8 }}>{label}…</span></div>;
}

export function ErrorNote({ error }: { error: string | null }) {
  return error ? <div className="note bad">{error}</div> : null;
}

export function Meter({ label, value, max = 1, fmt }: { label: string; value: number; max?: number; fmt?: (v: number) => string }) {
  return (
    <div className="meter">
      <span>{label}</span>
      <div className="bar"><i style={{ width: `${Math.max(0, Math.min(100, (value / (max || 1)) * 100))}%` }} /></div>
      <span className="num" style={{ textAlign: "right" }}>{fmt ? fmt(value) : value.toLocaleString()}</span>
    </div>
  );
}

// ------------------------------------------------------------------ charts (hand-built SVG, no dependency)
export function LineChart({ series, height = 240, yFmt = (v: number) => v.toFixed(0), band }: {
  series: { name: string; color: string; points: { x: string; y: number }[] }[];
  height?: number; yFmt?: (v: number) => string; band?: { x: string; lo: number; hi: number }[];
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(640);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver((e) => setW(Math.max(280, e[0].contentRect.width)));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  const xs = series[0]?.points.map((p) => p.x) || [];
  if (!xs.length) return <Empty title="No data yet" />;
  const all = series.flatMap((s) => s.points.map((p) => p.y)).concat(band ? band.flatMap((b) => [b.lo, b.hi]) : []);
  let lo = Math.min(...all), hi = Math.max(...all);
  const pad = (hi - lo) * 0.08 || 1;
  const nonNeg = lo >= 0;
  lo -= pad; hi += pad;
  if (nonNeg && lo < 0) lo = 0;
  const tickVals = Array.from({ length: 5 }, (_, i) => lo + ((hi - lo) * i) / 4);
  const L = Math.max(40, Math.max(...tickVals.map((v) => yFmt(v).length)) * 7 + 14), R = 12, T = 12, B = 26;
  const X = (i: number) => L + (i / Math.max(1, xs.length - 1)) * (w - L - R);
  const Y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (height - T - B);
  const ticks = 4;
  const every = Math.ceil(xs.length / Math.max(2, Math.floor(w / 90)));
  return (
    <div ref={ref} style={{ position: "relative" }}>
      <svg className="chart" width={w} height={height} role="img" aria-label={series.map((s) => s.name).join(", ")}
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGElement).getBoundingClientRect();
          const i = Math.round(((e.clientX - r.left - L) / (w - L - R)) * (xs.length - 1));
          setHover(i >= 0 && i < xs.length ? i : null);
        }}>
        <g className="grid">
          {Array.from({ length: ticks + 1 }, (_, i) => lo + ((hi - lo) * i) / ticks).map((v, i, arr) => {
            const lab = (x: number) => yFmt(x).replace(/^-0(\.0+)?$/, "0");
            const show = i === 0 || lab(v) !== lab(arr[i - 1]);
            return <g key={i}><line x1={L} x2={w - R} y1={Y(v)} y2={Y(v)} />{show && <text x={L - 8} y={Y(v) + 4} textAnchor="end">{lab(v)}</text>}</g>;
          })}
        </g>
        {xs.map((x, i) => {
          const last = i === xs.length - 1;
          if (!last && (i % every !== 0 || xs.length - 1 - i < every * 0.75)) return null;
          return <text key={x} x={X(i)} y={height - 6} textAnchor={last ? "end" : i === 0 ? "start" : "middle"}>{x}</text>;
        })}
        {band && (
          <path d={band.map((b, i) => `${i ? "L" : "M"}${X(i)},${Y(b.hi)}`).join("") + band.slice().reverse().map((b, j) => `L${X(band.length - 1 - j)},${Y(b.lo)}`).join("") + "Z"}
            fill="var(--primary-wash)" />
        )}
        {series.map((s) => (
          <path key={s.name} d={s.points.map((p, i) => `${i ? "L" : "M"}${X(i)},${Y(p.y)}`).join("")} fill="none" stroke={s.color} strokeWidth={2} />
        ))}
        {hover !== null && (
          <g>
            <line x1={X(hover)} x2={X(hover)} y1={T} y2={height - B} stroke="var(--ink)" strokeDasharray="3 3" />
            {series.map((s) => s.points[hover] && <circle key={s.name} cx={X(hover)} cy={Y(s.points[hover].y)} r={4} fill={s.color} stroke="#fff" strokeWidth={2} />)}
          </g>
        )}
      </svg>
      {hover !== null && (
        <div style={{ position: "absolute", top: 4, left: Math.min(X(hover) + 10, w - 170), background: "var(--ink)", color: "#fff", padding: "6px 9px",
          borderRadius: 4, fontSize: 12.5, pointerEvents: "none", whiteSpace: "nowrap" }}>
          <b>{xs[hover]}</b>
          {series.map((s) => <div key={s.name}>{s.name}: {s.points[hover] ? yFmt(s.points[hover].y) : "–"}</div>)}
        </div>
      )}
      {series.length > 1 && (
        <div className="row small" style={{ marginTop: 6 }}>
          {series.map((s) => <span key={s.name} className="row" style={{ gap: 6 }}><i className="dot" style={{ color: s.color }} />{s.name}</span>)}
        </div>
      )}
    </div>
  );
}

export function BarList({ items, fmt = (v: number) => v.toLocaleString(), color = "var(--primary)" }: { items: { label: string; value: number }[]; fmt?: (v: number) => string; color?: string }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  return (
    <div>
      {items.map((i) => (
        <div key={i.label} className="meter">
          <span>{i.label}</span>
          <div className="bar"><i style={{ width: `${(i.value / max) * 100}%`, background: color }} /></div>
          <span className="num" style={{ textAlign: "right" }}>{fmt(i.value)}</span>
        </div>
      ))}
    </div>
  );
}

export function Spark({ values, w = 120, h = 30, color = "var(--primary)" }: { values: number[]; w?: number; h?: number; color?: string }) {
  if (values.length < 2) return null;
  const lo = Math.min(...values), hi = Math.max(...values);
  const d = values.map((v, i) => `${i ? "L" : "M"}${(i / (values.length - 1)) * w},${h - 2 - ((v - lo) / (hi - lo || 1)) * (h - 4)}`).join("");
  return <svg width={w} height={h} aria-hidden><path d={d} fill="none" stroke={color} strokeWidth={1.6} /></svg>;
}

export function Mark({ s }: { s: "y" | "n" | "p" }) {
  return <span className={`mark ${s}`} aria-hidden>{s === "y" ? "✓" : s === "n" ? "✕" : "…"}</span>;
}

export function Copy({ text }: { text: string }) {
  const toast = useToast();
  return <button className="btn sm ghost" onClick={() => { navigator.clipboard.writeText(text); toast("Copied"); }}>Copy</button>;
}
