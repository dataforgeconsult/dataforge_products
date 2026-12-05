import DOMPurify from "dompurify";
import { marked } from "marked";
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

// ------------------------------------------------------------------ formatting
export const fmtNum = (n: any) => (n === null || n === undefined || n === "" ? "–" : Number(n).toLocaleString());
export const fmtPct = (n: any, d = 2) => (n === null || n === undefined ? "–" : `${(Number(n) * 100).toFixed(d)}%`);
export const fmtDur = (s: any) => {
  if (s === null || s === undefined) return "–";
  s = Number(s);
  if (s < 60) return `${s.toFixed(1)}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
  return `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m`;
};
export const parseTs = (t?: string | null) => (t ? new Date(t.endsWith("Z") || t.includes("+") ? t : t + "Z") : null);
export const fmtTime = (t?: string | null) => {
  const d = parseTs(t);
  return d ? d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "–";
};
export const ago = (t?: string | null) => {
  const d = parseTs(t);
  if (!d) return "–";
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
};

// ------------------------------------------------------------------ hooks
export function useAsync<T>(fn: () => Promise<T>, deps: any[] = [], opts: { poll?: number } = {}) {
  const [data, setData] = useState<T | undefined>();
  const [error, setError] = useState<any>();
  const [loading, setLoading] = useState(true);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      setData(await fnRef.current());
      setError(undefined);
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    load();
    if (opts.poll) {
      const t = setInterval(() => load(true), opts.poll);
      return () => clearInterval(t);
    }
  }, deps); // eslint-disable-line
  return { data, error, loading, reload: load, setData };
}

// ------------------------------------------------------------------ toasts
type Toast = { id: number; text: string; bad?: boolean };
const ToastCtx = createContext<(text: string, bad?: boolean) => void>(() => {});
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((text: string, bad = false) => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x, { id, text, bad }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), bad ? 7000 : 3500);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => <div key={t.id} className={`toast ${t.bad ? "bad" : ""}`}>{t.text}</div>)}
      </div>
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);
export const errText = (e: any): string => {
  const d = e?.detail;
  if (d?.errors) return `${d.message}: ${d.errors.map((x: any) => `${x.loc} — ${x.msg}`).join("; ")}`;
  if (Array.isArray(d)) return d.map((x: any) => `${(x.loc || []).join(".")}: ${x.msg}`).join("; ");
  return e?.message || String(e);
};

// ------------------------------------------------------------------ primitives
export function Spinner() { return <span className="spin" aria-label="Loading" />; }

export function Field({ label, required, help, error, children, className }: {
  label?: React.ReactNode; required?: boolean; help?: React.ReactNode; error?: React.ReactNode; children: React.ReactNode; className?: string;
}) {
  return (
    <div className={`field ${className || ""}`}>
      {label && <label className={required ? "req" : ""}>{label}</label>}
      {children}
      {error ? <div className="err">{error}</div> : help ? <div className="help">{help}</div> : null}
    </div>
  );
}

export function Pill({ status }: { status?: string }) {
  const s = (status || "").toUpperCase();
  const cls = ["COMPLETED", "MATCHED", "OK", "APPROVED", "ACTIVE", "ENABLED", "QUEUED (MANUAL)"].includes(s) ? "ok"
    : ["RUNNING", "QUEUED", "PENDING_REVIEW", "CANCEL_REQUESTED"].includes(s) ? "run"
    : ["FAILED", "CRITICAL", "REJECTED", "ERROR"].includes(s) ? "bad"
    : ["WARNING", "MISMATCHED", "SKIPPED", "CANCELLED"].includes(s) ? "warn" : "idle";
  const label = s ? s.charAt(0) + s.slice(1).toLowerCase().replace(/_/g, " ") : "–";
  return <span className={`pill ${cls}`}>{label}</span>;
}

export function Seg<T extends string>({ value, options, onChange }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <div className="seg" role="radiogroup">
      {options.map((o) => (
        <button type="button" role="radio" aria-checked={value === o.value} key={o.value} className={value === o.value ? "on" : ""} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

export function Tabs({ tabs, value, onChange }: { tabs: { id: string; label: React.ReactNode }[]; value: string; onChange: (id: string) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => <button key={t.id} role="tab" aria-selected={value === t.id} className={value === t.id ? "on" : ""} onClick={() => onChange(t.id)}>{t.label}</button>)}
    </div>
  );
}

export function Modal({ title, onClose, children, footer, wide }: { title: React.ReactNode; onClose: () => void; children: React.ReactNode; footer?: React.ReactNode; wide?: boolean }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "wide" : ""}`} role="dialog" aria-modal="true">
        <div className="modal-head"><h2 style={{ margin: 0 }}>{title}</h2><button className="btn ghost sm" onClick={onClose} aria-label="Close">Close</button></div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function Empty({ title, children, action }: { title: string; children?: React.ReactNode; action?: React.ReactNode }) {
  return <div className="empty"><h3>{title}</h3>{children && <p>{children}</p>}{action && <div style={{ marginTop: 12 }}>{action}</div>}</div>;
}

export function Loading({ error, loading, children }: { error?: any; loading?: boolean; children?: React.ReactNode }) {
  if (error) return <div className="notice bad">{errText(error)}</div>;
  if (loading) return <div className="row muted"><Spinner /> Loading…</div>;
  return <>{children}</>;
}

export function Markdown({ text }: { text?: string }) {
  const html = useMemo(() => DOMPurify.sanitize(marked.parse(text || "", { async: false }) as string), [text]);
  return <div className="md" dangerouslySetInnerHTML={{ __html: html }} />;
}

// ------------------------------------------------------------------ combobox: options + free text
export type Opt = { value: string; label?: string; hint?: string };
export function Combo({ value, onChange, options, loading, placeholder, onOpen, allowFree = true, emptyText, disabled, className }: {
  value: string; onChange: (v: string) => void; options: (Opt | string)[]; loading?: boolean; placeholder?: string;
  onOpen?: () => void; allowFree?: boolean; emptyText?: string; disabled?: boolean; className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState<string | null>(null);
  const [hl, setHl] = useState(0);
  const ref = useRef<HTMLDivElement>(null);
  const opts: Opt[] = options.map((o) => (typeof o === "string" ? { value: o } : o));
  const f = (filter ?? "").toLowerCase();
  const shown = opts.filter((o) => !f || o.value.toLowerCase().includes(f) || (o.label || "").toLowerCase().includes(f)).slice(0, 300);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) { setOpen(false); setFilter(null); } };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const pick = (v: string) => { onChange(v); setOpen(false); setFilter(null); };
  return (
    <div className={`combo ${className || ""}`} ref={ref}>
      <input value={filter ?? value} placeholder={placeholder} disabled={disabled}
        onFocus={() => { setOpen(true); onOpen?.(); }}
        onChange={(e) => { setFilter(e.target.value); setOpen(true); setHl(0); if (allowFree) onChange(e.target.value); }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setHl((h) => Math.min(h + 1, shown.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setHl((h) => Math.max(h - 1, 0)); }
          else if (e.key === "Enter" && open && shown[hl]) { e.preventDefault(); pick(shown[hl].value); }
          else if (e.key === "Escape") { setOpen(false); setFilter(null); }
        }} />
      {loading && <span className="loading"><Spinner /></span>}
      {open && !disabled && (
        <div className="menu" role="listbox">
          {loading && !shown.length && <div className="status">Loading…</div>}
          {!loading && !shown.length && <div className="status">{emptyText || (allowFree ? "No suggestions — type a value" : "No options")}</div>}
          {shown.map((o, i) => (
            <div key={o.value + i} role="option" aria-selected={o.value === value} className={`opt ${i === hl ? "hl" : ""}`} onMouseDown={(e) => { e.preventDefault(); pick(o.value); }}>
              <span>{o.label || o.value}</span>{o.hint && <span className="t">{o.hint}</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ tag input
export function TagInput({ value, onChange, placeholder, suggestions = [] }: { value: string[]; onChange: (v: string[]) => void; placeholder?: string; suggestions?: string[] }) {
  const [text, setText] = useState("");
  const add = (t: string) => {
    const parts = t.split(/[,\s]+/).map((x) => x.trim()).filter(Boolean).filter((x) => !value.includes(x));
    if (parts.length) onChange([...value, ...parts]);
    setText("");
  };
  return (
    <div>
      <div className="chips" style={{ marginBottom: value.length ? 6 : 0 }}>
        {value.map((v) => <span className="chip" key={v}>{v}<button type="button" aria-label={`Remove ${v}`} onClick={() => onChange(value.filter((x) => x !== v))}>×</button></span>)}
      </div>
      {suggestions.length ? (
        <Combo value={text} onChange={(v) => { if (suggestions.includes(v)) add(v); else setText(v); }} options={suggestions.filter((s) => !value.includes(s))} placeholder={placeholder} />
      ) : (
        <input value={text} placeholder={placeholder} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(text); } }} onBlur={() => text && add(text)} />
      )}
    </div>
  );
}

// ------------------------------------------------------------------ key/value editor
export function KeyValues({ value, onChange, keyPlaceholder = "key", valuePlaceholder = "value", keyOptions }: {
  value: Record<string, any>; onChange: (v: Record<string, any>) => void; keyPlaceholder?: string; valuePlaceholder?: string; keyOptions?: string[];
}) {
  const entries = Object.entries(value || {});
  const set = (i: number, k: string, v: any) => {
    const e = [...entries];
    e[i] = [k, v];
    onChange(Object.fromEntries(e));
  };
  return (
    <div>
      {entries.map(([k, v], i) => (
        <div className="kv-row" key={i}>
          {keyOptions ? <Combo value={k} onChange={(x) => set(i, x, v)} options={keyOptions} placeholder={keyPlaceholder} /> :
            <input value={k} placeholder={keyPlaceholder} onChange={(e) => set(i, e.target.value, v)} />}
          <input value={typeof v === "object" ? JSON.stringify(v) : String(v ?? "")} placeholder={valuePlaceholder} onChange={(e) => set(i, k, e.target.value)} />
          <button type="button" className="btn ghost sm" onClick={() => onChange(Object.fromEntries(entries.filter((_, j) => j !== i)))}>Remove</button>
        </div>
      ))}
      <button type="button" className="btn sm" onClick={() => onChange({ ...value, [""]: "" })}>Add</button>
    </div>
  );
}

// ------------------------------------------------------------------ balance bar (signature visual)
export function BalanceBar({ m, compact }: { m: any; compact?: boolean }) {
  if (!m) return null;
  const parts = [
    { k: "fwd", v: m.forward_unmatched || 0, label: "Left only (forward)" },
    { k: "mm", v: m.mismatched || 0, label: "Mismatched" },
    { k: "mt", v: m.matched || 0, label: "Matched" },
    { k: "bwd", v: m.backward_unmatched || 0, label: "Right only (backward)" },
    { k: "dup", v: (m.duplicates_left || 0) + (m.duplicates_right || 0), label: "Duplicates" },
  ];
  const total = parts.reduce((a, p) => a + p.v, 0) || 1;
  if (compact) {
    return <div className="minibar" title={parts.map((p) => `${p.label}: ${fmtNum(p.v)}`).join("\n")}>{parts.map((p) => p.v ? <span key={p.k} className={`c-${p.k}`} style={{ width: `${(p.v / total) * 100}%` }} /> : null)}</div>;
  }
  return (
    <div className="balance">
      <div className="sides"><span>Left {fmtNum(m.left_count)}</span><span>{fmtPct(m.match_rate_forward)} matched</span><span>Right {fmtNum(m.right_count)}</span></div>
      <div className="bar" role="img" aria-label={parts.map((p) => `${p.label} ${p.v}`).join(", ")}>
        {parts.map((p) => p.v ? <span key={p.k} className={`c-${p.k}`} style={{ width: `${Math.max((p.v / total) * 100, 0.6)}%` }} /> : null)}
      </div>
      <div className="legend">{parts.map((p) => <span key={p.k}><i className={`c-${p.k}`} />{p.label} <b>{fmtNum(p.v)}</b></span>)}</div>
    </div>
  );
}

// ------------------------------------------------------------------ stage strip (run flow)
export function StageStrip({ stages, live }: { stages: any[]; live?: Record<string, string> }) {
  return (
    <div className="strip">
      {stages.map((s) => {
        const st = live?.[s.name] || s.status;
        return (
          <div key={s.name} className={`seg-stage ${st}`} title={s.error || ""}>
            <div className={`n ${st === "RUNNING" ? "seg-run" : ""}`} title={s.name}>{s.name.split(":").pop()}</div>
            <div className="k">{s.kind} · {st === "COMPLETED" ? fmtDur(s.duration_seconds) : (st || "pending").toLowerCase()}</div>
          </div>
        );
      })}
    </div>
  );
}

// tiny sparkline
export function Spark({ values, w = 220, h = 40 }: { values: number[]; w?: number; h?: number }) {
  if (!values.length) return null;
  const min = Math.min(...values), max = Math.max(...values);
  const pts = values.map((v, i) => `${(i / Math.max(values.length - 1, 1)) * w},${h - ((v - min) / (max - min || 1)) * (h - 4) - 2}`).join(" ");
  return <svg className="spark" width={w} height={h} aria-hidden="true"><polyline fill="none" stroke="var(--ledger)" strokeWidth="1.6" points={pts} /></svg>;
}
