import yaml from "js-yaml";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { Page } from "../components/Page";
import { ColumnsPreview, ConnectionPicker, ObjectPathPicker, SqlTablePicker, useCatalog, useDiscover } from "../components/connections";
import { Combo, Field, KeyValues, Seg, Spinner, TagInput, errText, useToast } from "../components/ui";
import { COMPARE_TYPES, FUZZY_METHODS, FuzzyTester, StatementOptions, StoredStatementPreview, UploadSourceModal } from "../components/sources";

// ============================================================ helpers
type Col = { name: string; type?: string };
const STEPS = [
  { id: "basics", label: "Basics" },
  { id: "vars", label: "Dates & variables" },
  { id: "datasets", label: "Data sources" },
  { id: "legs", label: "Matching legs" },
  { id: "outputs", label: "Notify & alert" },
  { id: "exec", label: "Execution" },
  { id: "review", label: "Review & save" },
] as const;
type StepId = (typeof STEPS)[number]["id"];
const OBJECT_CONNECTORS = ["s3", "storagegrid", "minio", "azure", "gcs", "hdfs", "file"];
const SINK_CATEGORIES = [
  { k: "exceptions", label: "All exceptions" },
  { k: "forward_unmatched", label: "Forward unmatched (left only)" },
  { k: "backward_unmatched", label: "Backward unmatched (right only)" },
  { k: "mismatched", label: "Mismatched" },
  { k: "duplicates", label: "Duplicates" },
  { k: "matched", label: "Matched pairs" },
];
const CONSOLIDATED_SINKS = [
  { k: "consolidated", label: "Consolidated (every anchor record, status in each source)" },
  { k: "consolidated_exceptions", label: "Consolidated exceptions (not matched everywhere)" },
];
const NEW_RECON = {
  recon_id: "", name: "", description: "", owner: "", tags: [],
  parameters: { run_date: "{{ (scheduled_at or today()) | date_add(-1) }}" },
  variables: {
    business_date: { value: "{{ run_date }}", type: "date" },
    file_tag: "{{ business_date | date_format('yyyyMMdd') }}",
  },
  datasets: [], legs: [], notifications: { always: [], on_failure: [], on_alert: [] }, alerts: { min_match_rate: 0.99 },
};

/** Remove empty values so optional fields don't fail validation; keep false and 0. */
export function clean(v: any): any {
  if (Array.isArray(v)) return v.map(clean).filter((x) => x !== undefined);
  if (v && typeof v === "object") {
    const o: any = {};
    for (const [k, x] of Object.entries(v)) {
      const c = clean(x);
      if (c === undefined || c === "" || c === null) continue;
      if (Array.isArray(c) && c.length === 0 && !["transforms"].includes(k)) continue;
      if (typeof c === "object" && !Array.isArray(c) && Object.keys(c).length === 0 && !["options", "output", "parameters", "variables"].includes(k)) continue;
      o[k] = c;
    }
    if ("" in o) delete o[""];
    return o;
  }
  return v;
}
const upd = <T,>(arr: T[], i: number, x: T) => arr.map((a, j) => (j === i ? x : a));
const del = <T,>(arr: T[], i: number) => arr.filter((_, j) => j !== i);
const move = <T,>(arr: T[], i: number, d: number) => { const a = [...arr]; const j = i + d; if (j < 0 || j >= a.length) return a; [a[i], a[j]] = [a[j], a[i]]; return a; };
const ident = (s: string) => s.replace(/[^A-Za-z0-9_]/g, "_").replace(/^([0-9])/, "_$1");

// ============================================================ wizard
export default function Wizard() {
  const { id } = useParams();
  const loc = useLocation() as any;
  const nav = useNavigate();
  const toast = useToast();
  const cat = useCatalog();
  const editing = !!id;
  const [draft, setDraft] = useState<any>(null);
  const [step, setStep] = useState<StepId>("basics");
  const [cols, setCols] = useState<Record<string, { loading?: boolean; cols: Col[]; note?: string; error?: string }>>({});
  const [connTypes, setConnTypes] = useState<Record<string, string>>({});
  const [validation, setValidation] = useState<any>();
  const [saved, setSaved] = useState<any>();

  useEffect(() => {
    if (editing) api.recon(id!).then((r) => setDraft(r.config)).catch((e) => toast(errText(e), true));
    else if (loc.state?.yaml) { try { setDraft({ ...NEW_RECON, ...(yaml.load(loc.state.yaml) as any) }); } catch (e) { toast(`Could not read YAML: ${e}`, true); setDraft(NEW_RECON); } }
    else setDraft(structuredClone(NEW_RECON));
  }, [id]); // eslint-disable-line
  const refreshConns = useCallback(() => api.connections().then((l) => setConnTypes(Object.fromEntries(l.map((c: any) => [c.name, c.type])))), []);
  useEffect(() => { refreshConns(); }, [refreshConns]);

  const set = (patch: any) => { setDraft((d: any) => ({ ...d, ...patch })); setValidation(undefined); };
  const datasets: any[] = draft?.datasets || [];
  const legs: any[] = draft?.legs || [];

  // ---------------- columns for datasets, temp views and leg views
  const loadCols = useCallback(async (dsName: string) => {
    setCols((c) => ({ ...c, [dsName]: { ...(c[dsName] || { cols: [] }), loading: true, error: undefined } }));
    try {
      const r = await api.datasetColumns(clean(draftRef.current), dsName);
      let list: Col[] = r.columns || [];
      if (r.derived_from?.length) {  // temp view: suggest columns of referenced datasets
        const extra = r.derived_from.flatMap((n: string) => cols[n]?.cols || []);
        list = [...list, ...extra.filter((x: Col) => !list.some((y) => y.name === x.name))];
      }
      setCols((c) => ({ ...c, [dsName]: { cols: list, note: r.note || (r.resolved_file ? `Columns read from ${r.resolved_file}` : undefined) } }));
    } catch (e) {
      setCols((c) => ({ ...c, [dsName]: { cols: c[dsName]?.cols || [], error: errText(e) } }));
    }
  }, [cols]);
  const draftRef = useRef<any>(draft);
  draftRef.current = draft;

  const sourceColumns = useCallback((src: string): Col[] => {
    const ds = datasets.find((d) => d.name === src || d.tempview === src);
    if (ds) return cols[ds.name]?.cols || [];
    for (const l of legs) {
      if (src === `${l.name}_forward_unmatched`) return sourceColumns(l.left);
      if (src === `${l.name}_backward_unmatched`) return sourceColumns(l.right);
      if (src === `${l.name}_consolidated_exceptions` || src === `${l.name}_consolidated`) return sourceColumns(l.left);
    }
    return [];
  }, [datasets, legs, cols]);

  // fetch columns for every dataset once connections are known
  useEffect(() => {
    if (!draft) return;
    datasets.forEach((d) => { if (d.name && !cols[d.name] && (d.connection || d.connector === "tempview" || d.connector === "bank_statement")) loadCols(d.name); });
  }, [draft?.datasets?.length, Object.keys(connTypes).length]); // eslint-disable-line

  if (!draft || !cat) return <Page title={editing ? `Edit ${id}` : "Onboard reconciliation"}><Spinner /></Page>;

  const stepErrors = (sid: string) => {
    const errs = validation?.errors || [];
    const map: Record<string, string[]> = { basics: ["recon_id", "name", "owner", "tags", "description"], vars: ["parameters", "variables"],
      datasets: ["datasets", "pipeline"], legs: ["legs", "default_output"], outputs: ["notifications", "alerts", "metrics_sink"], exec: ["execution", "spark_conf", "resume"] };
    return errs.filter((e: any) => (map[sid] || []).some((p) => (e.loc || "").startsWith(p)));
  };
  const idx = STEPS.findIndex((s) => s.id === step);

  return (
    <Page title={editing ? `Edit ${id}` : "Onboard a reconciliation"} crumbs={[{ to: "/recons", label: "Reconciliations" }, { label: editing ? id! : "New" }]}
      actions={<><button className="btn" onClick={() => setStep("review")}>Review & save</button></>}>
      <div className="wizard">
        <nav className="steps" aria-label="Steps">
          {STEPS.map((s, i) => {
            const bad = stepErrors(s.id).length > 0;
            return <button key={s.id} className={`${step === s.id ? "on" : ""} ${bad ? "err" : i < idx ? "done" : ""}`} onClick={() => setStep(s.id)}>
              <span className="i">{bad ? "!" : i < idx ? "✓" : i + 1}</span>{s.label}</button>;
          })}
        </nav>
        <div className="stack">
          {step === "basics" && <Basics draft={draft} set={set} editing={editing} />}
          {step === "vars" && <Variables draft={draft} set={set} />}
          {step === "datasets" && <Datasets draft={draft} set={set} cat={cat} connTypes={connTypes} refreshConns={refreshConns} cols={cols} loadCols={loadCols} />}
          {step === "legs" && <Legs draft={draft} set={set} sourceColumns={sourceColumns} cat={cat} />}
          {step === "outputs" && <Outputs draft={draft} set={set} cat={cat} />}
          {step === "exec" && <Execution draft={draft} set={set} />}
          {step === "review" && <Review draft={draft} editing={editing} validation={validation} setValidation={setValidation} saved={saved} setSaved={setSaved} />}
          {stepErrors(step).length > 0 && <div className="notice bad">{stepErrors(step).map((e: any, i: number) => <div key={i}><b>{e.loc}</b>: {e.msg}</div>)}</div>}
          <div className="row">
            {idx > 0 && <button className="btn" onClick={() => setStep(STEPS[idx - 1].id)}>Back</button>}
            <span className="spacer" />
            {idx < STEPS.length - 1 && <button className="btn primary" onClick={() => setStep(STEPS[idx + 1].id)}>Continue to {STEPS[idx + 1].label.toLowerCase()}</button>}
          </div>
        </div>
      </div>
    </Page>
  );
}

// ============================================================ step: basics
function Basics({ draft, set, editing }: any) {
  return (
    <div className="panel">
      <h2>What is this reconciliation?</h2>
      <div className="form-grid">
        <Field label="Recon ID" required help="Stable identifier used in runs, schedules and file paths">
          <input value={draft.recon_id} disabled={editing} onChange={(e) => set({ recon_id: e.target.value.replace(/[^A-Za-z0-9_-]/g, "_") })} placeholder="card_settlement_daily" />
        </Field>
        <Field label="Display name" required><input value={draft.name} onChange={(e) => set({ name: e.target.value })} placeholder="Card settlement daily" /></Field>
        <Field label="Owner (email or team)"><input value={draft.owner || ""} onChange={(e) => set({ owner: e.target.value })} placeholder="recon-ops@dataforgenigeria.com" /></Field>
        <Field label="Tags"><TagInput value={draft.tags || []} onChange={(tags) => set({ tags })} placeholder="cards, settlement" /></Field>
        <Field label="Description" className="wide"><textarea value={draft.description || ""} onChange={(e) => set({ description: e.target.value })} /></Field>
        {editing && <Field label="What changed in this version?" className="wide"><input value={draft.version_comment || ""} onChange={(e) => set({ version_comment: e.target.value })} /></Field>}
      </div>
    </div>
  );
}

// ============================================================ step: variables
const VAR_TYPES = ["string", "date", "datetime", "int", "float", "bool", "list"];
function Variables({ draft, set }: any) {
  const [ctx, setCtx] = useState<any>();
  const vars: [string, any][] = Object.entries(draft.variables || {});
  useEffect(() => {
    const t = setTimeout(() => api.draftContext(clean({ parameters: draft.parameters, variables: draft.variables, recon_id: draft.recon_id, name: draft.name }))
      .then(setCtx).catch((e) => setCtx({ ok: false, error: errText(e) })), 400);
    return () => clearTimeout(t);
  }, [JSON.stringify(draft.parameters), JSON.stringify(draft.variables)]); // eslint-disable-line
  const setVar = (i: number, name: string, spec: any) => {
    const e = [...vars];
    e[i] = [name, spec];
    set({ variables: Object.fromEntries(e) });
  };
  const specOf = (v: any) => (typeof v === "object" && v !== null && !Array.isArray(v) ? v : { value: v, type: "string" });
  return (
    <>
      <div className="panel">
        <h2>Run parameters</h2>
        <p className="muted">Values a run can override (manual trigger, schedule or API). The default <code>run_date</code> is the day before the scheduled time.</p>
        <KeyValues value={draft.parameters || {}} onChange={(parameters) => set({ parameters })} keyPlaceholder="run_date" valuePlaceholder="{{ (scheduled_at or today()) | date_add(-1) }}" />
      </div>
      <div className="panel">
        <h2>Variables</h2>
        <p className="muted">Formatted values used in queries, paths and file names. A variable can use parameters and earlier variables.</p>
        {vars.map(([name, raw], i) => {
          const s = specOf(raw);
          return (
            <div key={i} className="rowedit" style={{ gridTemplateColumns: "180px 1fr 120px 160px auto" }}>
              <Field label={i === 0 ? "Name" : undefined}><input value={name} onChange={(e) => setVar(i, ident(e.target.value), raw)} /></Field>
              <Field label={i === 0 ? "Value or template" : undefined}><input className="code" value={String(s.value ?? "")} onChange={(e) => setVar(i, name, s.type === "string" && !s.format ? e.target.value : { ...s, value: e.target.value })} /></Field>
              <Field label={i === 0 ? "Type" : undefined}><select value={s.type || "string"} onChange={(e) => setVar(i, name, { ...s, type: e.target.value })}>{VAR_TYPES.map((t) => <option key={t}>{t}</option>)}</select></Field>
              <Field label={i === 0 ? "Output format" : undefined}><input className="code" value={s.format || ""} placeholder="yyyyMMdd" onChange={(e) => setVar(i, name, { ...s, format: e.target.value })} /></Field>
              <button className="btn ghost sm" onClick={() => set({ variables: Object.fromEntries(vars.filter((_, j) => j !== i)) })}>Remove</button>
            </div>
          );
        })}
        <button className="btn sm" onClick={() => set({ variables: { ...draft.variables, [`var_${vars.length + 1}`]: "" } })}>Add variable</button>
        <hr className="rule" />
        <h3>Resolved values for a run today</h3>
        {!ctx ? <Spinner /> : ctx.ok ? (
          <table className="t"><tbody>{Object.entries(ctx.values).filter(([k]) => !["run_ts", "attempt", "version", "run_id"].includes(k)).map(([k, v]) => (
            <tr key={k}><td style={{ width: 220 }}><code>{k}</code></td><td><code>{String(v)}</code></td></tr>))}</tbody></table>
        ) : <div className="notice bad">{ctx.error}</div>}
        <details style={{ marginTop: 12 }}><summary className="small">Formatting reference</summary>
          <table className="t small" style={{ marginTop: 8 }}><tbody>
            {[["{{ business_date | date_format('dd-MMM-yyyy') | upper }}", "05-NOV-2026"], ["{{ business_date | date_add(-1) }}", "previous day"],
              ["{{ business_date | add_months(-1) | date_format('yyyyMM') }}", "202610"], ["{{ month_start(business_date) }} / month_end", "first / last day"],
              ["{{ concat('STL_', file_tag, '_', region) }}", "concatenation"], ["{{ channels | sql_in }}", "('POS', 'ATM')"],
              ["{{ secret('CORE_DB_PASSWORD') }}", "secret from environment"], ["{{ 42 | lpad(6) }}", "000042"]].map(([a, b]) => <tr key={a}><td><code>{a}</code></td><td className="muted">{b}</td></tr>)}
          </tbody></table></details>
      </div>
    </>
  );
}

// ============================================================ step: datasets
function Datasets({ draft, set, cat, connTypes, refreshConns, cols, loadCols }: any) {
  const [open, setOpen] = useState<number>(draft.datasets.length ? -1 : 0);
  const [uploading, setUploading] = useState(false);
  const ds: any[] = draft.datasets;
  const add = () => {
    const name = `source_${ds.length + 1}`;
    set({ datasets: [...ds, { name, connector: "jdbc", persist: "MEMORY_AND_DISK" }] });
    setOpen(ds.length);
  };
  return (
    <>
      <div className="panel">
        <div className="panel-head"><h2>Data sources</h2>
          <div className="row"><button className="btn" onClick={() => setUploading(true)}>Upload a file</button><button className="btn primary" onClick={add}>Add data source</button></div></div>
        <p className="muted">Each source is read once per run, kept in memory, and registered as a view that later sources and legs can use. Upload a file (a data extract or a bank statement) to keep it on the Reconix server, in file storage or in a database table and use it straight away.</p>
        {uploading && <UploadSourceModal existing={ds.map((d) => d.name)} onClose={() => setUploading(false)}
          onDone={(dataset) => { refreshConns(); set({ datasets: [...ds, { persist: "MEMORY_AND_DISK", ...dataset }] }); setOpen(ds.length); }} />}
        {ds.length === 0 && <div className="empty"><h3>No data sources yet</h3><p>Add the systems you are reconciling, for example the switch database and the core-banking extract.</p></div>}
      </div>
      {ds.map((d, i) => (
        <div className="item" key={i}>
          <div className="item-head" onClick={() => setOpen(open === i ? -1 : i)}>
            <span className="name">{d.name}</span>
            <span className="muted small">{cat.dataset_connectors.find((c: any) => c.connector === d.connector)?.label}{d.connection ? ` · ${d.connection}` : ""}</span>
            <span className="spacer" />
            {cols[d.name]?.cols?.length ? <span className="muted small">{cols[d.name].cols.length} columns</span> : null}
            <button className="btn ghost sm" onClick={(e) => { e.stopPropagation(); set({ datasets: move(ds, i, -1) }); }} aria-label="Move up">↑</button>
            <button className="btn ghost sm" onClick={(e) => { e.stopPropagation(); set({ datasets: move(ds, i, 1) }); }} aria-label="Move down">↓</button>
            <button className="btn ghost sm" onClick={(e) => { e.stopPropagation(); if (confirm(`Remove ${d.name}?`)) set({ datasets: del(ds, i) }); }}>Remove</button>
          </div>
          {open === i && (
            <div className="item-body">
              <DatasetEditor d={d} onChange={(x: any) => set({ datasets: upd(ds, i, x) })} cat={cat} connType={connTypes[d.connection]}
                refreshConns={refreshConns} others={ds.filter((_, j) => j < i)} colState={cols[d.name]} loadCols={() => loadCols(d.name)} />
            </div>
          )}
        </div>
      ))}
    </>
  );
}

function DatasetEditor({ d, onChange, cat, connType, refreshConns, others, colState, loadCols }: any) {
  const c = (patch: any) => onChange({ ...d, ...patch });
  const dc = cat.dataset_connectors.find((x: any) => x.connector === d.connector) || {};
  const [mode, setMode] = useState<"table" | "query">(d.query ? "query" : "table");
  const [preview, setPreview] = useState<any>();
  const colNames = (colState?.cols || []).map((x: Col) => x.name);
  const isObj = OBJECT_CONNECTORS.includes(d.connector);
  // auto-load columns when the location changes
  const sig = JSON.stringify([d.connection, d.table, d.query, d.path, d.bucket, d.format, d.topic, d.database, d.options?.delimiter]);
  useEffect(() => { const t = setTimeout(() => { if ((d.connection || d.connector === "bank_statement") && (d.table || d.query || d.path || d.topic)) loadCols(); }, 600); return () => clearTimeout(t); }, [sig, JSON.stringify(d.derived_columns)]); // eslint-disable-line
  const kafkaTopics = useDiscover(d.connector === "kafka" ? d.connection : undefined, "topics", {});
  const mongoDbs = useDiscover(d.connector === "mongodb" ? d.connection : undefined, "databases", {});
  const mongoCols = useDiscover(d.connector === "mongodb" ? d.connection : undefined, "tables", { database: d.database }, !!d.database);

  return (
    <div className="stack">
      <div className="form-grid">
        <Field label="Source name" required help="Also the view name used in SQL and legs">
          <input value={d.name} onChange={(e) => c({ name: ident(e.target.value) })} />
        </Field>
        <Field label="Source type" required>
          <select value={d.connector} onChange={(e) => c({ connector: e.target.value, connection: undefined, table: undefined, query: undefined, path: undefined, format: undefined })}>
            {cat.dataset_connectors.map((x: any) => <option key={x.connector} value={x.connector}>{x.label}</option>)}
          </select>
        </Field>
        {dc.connection_types?.length > 0 && (
          <Field label={dc.connection_optional ? "Where the statement is stored" : "Connection"} required={!dc.connection_optional} className="wide"
            help={dc.connection_optional ? "A file storage connection, or none for a file on the Reconix server (uploaded files)" : undefined}>
            <ConnectionPicker types={dc.connection_types} value={d.connection} onChange={(n) => { refreshConns(); c({ connection: n || undefined }); }} />
          </Field>
        )}
      </div>
      {d.connector === "bank_statement" && (
        <div className="sub">
          {d.connection && connType ? (
            <ObjectPathPicker connection={d.connection} connType={connType} bucket={d.bucket} path={Array.isArray(d.path) ? d.path[0] : d.path || ""}
              onChange={(bucket, path) => c({ bucket, path })} />
          ) : (
            <Field label="Statement file or folder" required help="Path on the Reconix server or shared storage, e.g. file:///data/reconix/uploads/…/statement.pdf. Folders read every statement in them; variables such as {{ file_tag }} are allowed.">
              <input className="code" value={Array.isArray(d.path) ? d.path.join(", ") : d.path || ""} onChange={(e) => c({ path: e.target.value })} />
            </Field>
          )}
          <h3 style={{ marginTop: 14 }}>Which transactions to read</h3>
          <StatementOptions value={d.statement} onChange={(statement) => c({ statement })} />
          <div style={{ marginTop: 12 }}><StoredStatementPreview d={d} /></div>
        </div>
      )}

      {/* ---------- location */}
      {d.connector === "jdbc" && d.connection && connType && (
        <div className="sub">
          <div className="row" style={{ marginBottom: 10 }}>
            <Seg value={mode} onChange={(m) => { setMode(m); c(m === "table" ? { query: undefined } : { table: undefined }); }} options={[{ value: "table", label: "Pick a table" }, { value: "query", label: "Write SQL" }]} />
          </div>
          {mode === "table" ? (
            <SqlTablePicker connection={d.connection} connType={connType} database={d.database} table={d.table} onChange={(database, table) => c({ database, table })} />
          ) : (
            <Field label="SQL query (runs on the source database)" help="Filter to the business date here so only that slice is read, e.g. WHERE txn_date = DATE '{{ business_date }}'">
              <textarea className="code" rows={6} value={d.query || ""} onChange={(e) => c({ query: e.target.value })} />
            </Field>
          )}
          <div className="form-grid" style={{ marginTop: 12 }}>
            <Field label="Parallel read column" help="Numeric or date column used to split the read">
              <Combo value={d.partitioning?.column || ""} options={colNames} onChange={(v) => c({ partitioning: { ...(d.partitioning || {}), column: v } })} placeholder="tran_id" />
            </Field>
            <Field label="Parallel connections"><input type="number" min={1} value={d.partitioning?.num_partitions ?? ""} placeholder="8" onChange={(e) => c({ partitioning: { ...(d.partitioning || {}), num_partitions: e.target.value ? Number(e.target.value) : undefined } })} /></Field>
            <Field label="Fetch size"><input type="number" value={d.options?.fetchsize ?? ""} placeholder="10000" onChange={(e) => c({ options: { ...(d.options || {}), fetchsize: e.target.value ? Number(e.target.value) : undefined } })} /></Field>
          </div>
        </div>
      )}
      {isObj && d.connection && connType && (
        <div className="sub">
          <ObjectPathPicker connection={d.connection} connType={connType} bucket={d.bucket} path={d.path || ""}
            onChange={(bucket, path, format) => c({ bucket, path, format: format || d.format })} />
          <div className="form-grid" style={{ marginTop: 12 }}>
            <Field label="File format" required><select value={d.format || ""} onChange={(e) => c({ format: e.target.value })}><option value="">Select…</option>{cat.file_formats.map((f: string) => <option key={f}>{f}</option>)}</select></Field>
            {d.format === "csv" && <>
              <Field label="Delimiter"><input value={d.options?.delimiter ?? ""} placeholder="," onChange={(e) => c({ options: { ...(d.options || {}), delimiter: e.target.value } })} /></Field>
              <Field label="Has header row"><select value={d.options?.header ?? "true"} onChange={(e) => c({ options: { ...(d.options || {}), header: e.target.value } })}><option value="true">Yes</option><option value="false">No</option></select></Field>
            </>}
            <Field label="Schema (optional DDL)" className="wide" help="Fixes column types instead of inferring them, e.g. ref STRING, amount DECIMAL(18,2)">
              <input className="code" value={d.schema || ""} onChange={(e) => c({ schema: e.target.value })} />
            </Field>
          </div>
        </div>
      )}
      {d.connector === "kafka" && d.connection && (
        <div className="sub form-grid">
          <Field label="Topic" required error={kafkaTopics.error}><Combo value={d.topic || ""} loading={kafkaTopics.loading} options={kafkaTopics.items.map((t: any) => t.name)} onChange={(v) => c({ topic: v })} /></Field>
          <Field label="Message schema (JSON, DDL)" className="wide"><input className="code" value={d.schema || ""} onChange={(e) => c({ schema: e.target.value })} placeholder="txn_ref STRING, amount DECIMAL(18,2)" /></Field>
          <Field label="Starting offsets"><input value={d.options?.startingOffsets || ""} placeholder="earliest" onChange={(e) => c({ options: { ...(d.options || {}), startingOffsets: e.target.value } })} /></Field>
        </div>
      )}
      {d.connector === "mongodb" && d.connection && (
        <div className="sub form-grid">
          <Field label="Database" error={mongoDbs.error}><Combo value={d.database || ""} loading={mongoDbs.loading} options={mongoDbs.items.map((x: any) => x.name)} onChange={(v) => c({ database: v })} /></Field>
          <Field label="Collection" required error={mongoCols.error}><Combo value={d.table || ""} loading={mongoCols.loading} options={mongoCols.items.map((x: any) => x.name)} onChange={(v) => c({ table: v })} /></Field>
        </div>
      )}
      {d.connector === "http" && d.connection && (
        <div className="sub form-grid">
          <Field label="Path" help="Appended to the connection base URL"><input className="code" value={d.path || ""} onChange={(e) => c({ path: e.target.value })} placeholder="/fx?date={{ business_date }}" /></Field>
          <Field label="Records path" help="Dot path to the list of records in the response"><input className="code" value={d.options?.records_path || ""} onChange={(e) => c({ options: { ...(d.options || {}), records_path: e.target.value } })} placeholder="data.items" /></Field>
        </div>
      )}
      {d.connector === "tempview" && (
        <div className="sub">
          <Field label="SQL over earlier sources" required help={<>Available views: {others.length ? others.map((o: any) => <code key={o.name} style={{ marginRight: 6 }}>{o.tempview || o.name}</code>) : "add sources above first"}</>}>
            <textarea className="code" rows={6} value={d.query || ""} onChange={(e) => c({ query: e.target.value })} placeholder={`SELECT s.*, '{{ file_tag }}' AS batch\nFROM ${others[0]?.name || "switch"} s WHERE response_code = '00'`} />
          </Field>
        </div>
      )}
      {d.connector === "table" && (
        <div className="sub form-grid"><Field label="Catalog table" required><input className="code" value={d.table || ""} onChange={(e) => c({ table: e.target.value })} placeholder="finance.txn_daily" /></Field></div>
      )}
      {d.connector === "spark_format" && (
        <div className="sub form-grid">
          <Field label="Spark format" required><input value={d.format || ""} onChange={(e) => c({ format: e.target.value })} placeholder="snowflake" /></Field>
          <Field label="Path (optional)"><input className="code" value={d.path || ""} onChange={(e) => c({ path: e.target.value })} /></Field>
          <Field label="Options" className="wide"><KeyValues value={d.options || {}} onChange={(options) => c({ options })} /></Field>
        </div>
      )}
      {d.connector === "custom" && (
        <div className="sub form-grid"><Field label="Plugin" required help="python module:function(spark, config, context)"><input className="code" value={d.plugin || ""} onChange={(e) => c({ plugin: e.target.value })} /></Field></div>
      )}

      {/* ---------- columns */}
      <div className="sub">
        <div className="row"><h3 style={{ margin: 0 }}>Columns</h3>
          <button className="btn sm" onClick={loadCols} disabled={colState?.loading}>{colState?.loading ? <Spinner /> : null}Reload columns</button>
          {d.connection && (d.table || d.query || d.path || d.topic) && d.connector !== "kafka" &&
            <button className="btn sm" onClick={() => setPreview(isObj ? { bucket: d.bucket, path: d.path, format: d.format, options: d.options } :
              d.connector === "mongodb" ? { database: d.database, collection: d.table } :
              d.query ? { query: d.query, database: d.database } : { table: (d.table || "").split(".").pop(), schema: (d.table || "").includes(".") ? d.table.split(".").slice(0, -1).join(".") : undefined, database: d.database })}>Preview data</button>}
        </div>
        {colState?.error && <div className="notice bad" style={{ marginTop: 8 }}>{colState.error}</div>}
        {colState?.note && <p className="muted small" style={{ marginTop: 6 }}>{colState.note}</p>}
        <div className="chips" style={{ marginTop: 8 }}>{(colState?.cols || []).map((x: Col) => <span className="chip" key={x.name} title={x.type}>{x.name}<span className="muted small">{x.type}</span></span>)}</div>
        {!colState?.cols?.length && !colState?.loading && <p className="muted small" style={{ marginTop: 6 }}>Columns appear once the source location is set.</p>}
      </div>
      {preview && <ColumnsPreview connection={d.connection} refObj={preview} onClose={() => setPreview(undefined)} />}

      {/* ---------- shaping */}
      <details className="sub"><summary><b>Format, derive and filter columns</b> <span className="muted small">— dates, amounts with commas, concatenations</span></summary>
        <div style={{ marginTop: 12 }}>
          <h3>Column formatting</h3>
          {(d.column_formats || []).map((f: any, i: number) => (
            <div key={i} className="rowedit" style={{ gridTemplateColumns: "1.2fr 1fr 1fr 1fr 1fr auto" }}>
              <Field label={i === 0 ? "Column" : undefined}><Combo value={f.column || ""} options={colNames} onChange={(v) => c({ column_formats: upd(d.column_formats, i, { ...f, column: v }) })} /></Field>
              <Field label={i === 0 ? "Convert to" : undefined}><select value={f.type || ""} onChange={(e) => c({ column_formats: upd(d.column_formats, i, { ...f, type: e.target.value || undefined }) })}>
                <option value="">(keep type)</option>{["string", "date", "timestamp", "decimal", "int", "long", "double", "boolean"].map((t) => <option key={t}>{t}</option>)}</select></Field>
              <Field label={i === 0 ? "Input date format" : undefined}><input className="code" value={f.input_format || ""} placeholder="dd/MM/yyyy" onChange={(e) => c({ column_formats: upd(d.column_formats, i, { ...f, input_format: e.target.value }) })} /></Field>
              <Field label={i === 0 ? "Remove characters" : undefined}><input className="code" value={f.regex_replace?.[0] || ""} placeholder="," onChange={(e) => c({ column_formats: upd(d.column_formats, i, { ...f, regex_replace: e.target.value ? [e.target.value, ""] : undefined }) })} /></Field>
              <Field label={i === 0 ? "Rename to" : undefined}><input value={f.rename_to || ""} onChange={(e) => c({ column_formats: upd(d.column_formats, i, { ...f, rename_to: e.target.value }) })} /></Field>
              <div className="row" style={{ flexWrap: "nowrap" }}>
                <label className="check small"><input type="checkbox" checked={!!f.trim} onChange={(e) => c({ column_formats: upd(d.column_formats, i, { ...f, trim: e.target.checked })})} />Trim</label>
                <label className="check small"><input type="checkbox" checked={!!f.upper} onChange={(e) => c({ column_formats: upd(d.column_formats, i, { ...f, upper: e.target.checked })})} />Upper</label>
                <button className="btn ghost sm" onClick={() => c({ column_formats: del(d.column_formats, i) })}>Remove</button>
              </div>
            </div>
          ))}
          <button className="btn sm" onClick={() => c({ column_formats: [...(d.column_formats || []), { column: "" }] })}>Add column format</button>
          <h3 style={{ marginTop: 16 }}>Derived columns</h3>
          <p className="muted small">Spark SQL expressions, e.g. <code>concat_ws('-', terminal_id, stan)</code> or <code>to_date(txn_time)</code></p>
          <KeyValues value={d.derived_columns || {}} onChange={(derived_columns) => c({ derived_columns })} keyPlaceholder="new column" valuePlaceholder="expression" />
          <div className="form-grid" style={{ marginTop: 12 }}>
            <Field label="Filter rows" className="wide" help="Spark SQL condition applied after reading"><input className="code" value={d.filter || ""} onChange={(e) => c({ filter: e.target.value })} placeholder="response_code = '00'" /></Field>
            <Field label="Keep only these columns" className="wide"><TagInput value={d.select || []} onChange={(select) => c({ select })} suggestions={colNames} placeholder="all columns" /></Field>
          </div>
        </div>
      </details>
      <details className="sub"><summary><b>Performance and view name</b></summary>
        <div className="form-grid" style={{ marginTop: 12 }}>
          <Field label="View name" help="Defaults to the source name"><input value={d.tempview || ""} placeholder={d.name} onChange={(e) => c({ tempview: ident(e.target.value) || undefined })} /></Field>
          <Field label="Keep in memory"><select value={d.persist ?? "MEMORY_AND_DISK"} onChange={(e) => c({ persist: e.target.value || null })}>
            {["MEMORY_AND_DISK", "MEMORY_ONLY", "DISK_ONLY", "MEMORY_AND_DISK_2"].map((x) => <option key={x}>{x}</option>)}<option value="">Don't persist</option></select></Field>
          <Field label="Repartition into"><input type="number" value={d.repartition?.num ?? ""} onChange={(e) => c({ repartition: { ...(d.repartition || {}), num: e.target.value ? Number(e.target.value) : undefined } })} placeholder="200" /></Field>
          <Field label="Repartition by"><TagInput value={d.repartition?.columns || []} onChange={(columns) => c({ repartition: { ...(d.repartition || {}), columns } })} suggestions={colNames} placeholder="join key" /></Field>
          <Field label="Checkpoint for resume"><select value={d.checkpoint === undefined ? "" : String(d.checkpoint)} onChange={(e) => c({ checkpoint: e.target.value === "" ? undefined : e.target.value === "true" })}><option value="">Recon default</option><option value="true">Yes</option><option value="false">No</option></select></Field>
        </div>
      </details>
    </div>
  );
}

// ============================================================ step: legs
function Legs({ draft, set, sourceColumns, cat }: any) {
  const legs: any[] = draft.legs;
  const [open, setOpen] = useState<number>(legs.length ? -1 : 0);
  const sourcesBefore = (i: number) => [
    ...draft.datasets.map((d: any) => ({ value: d.tempview || d.name, hint: "source" })),
    ...legs.slice(0, i).flatMap((l: any) => [
      ...(l.direction !== "backward" ? [{ value: `${l.name}_forward_unmatched`, hint: `${l.name}: left only` }] : []),
      ...(l.direction !== "forward" ? [{ value: `${l.name}_backward_unmatched`, hint: `${l.name}: right only` }] : []),
      ...((l.additional_sources || []).length ? [{ value: `${l.name}_consolidated_exceptions`, hint: `${l.name}: not matched in every source` }] : []),
    ]),
  ];
  const add = () => {
    const d = draft.datasets;
    set({ legs: [...legs, { name: `leg_${legs.length + 1}`, left: d[0]?.tempview || d[0]?.name || "", right: d[1]?.tempview || d[1]?.name || "", direction: "both", keys: [{ left: "", right: "" }], compare: [], duplicates: "flag" }] });
    setOpen(legs.length);
  };
  return (
    <>
      <div className="panel">
        <div className="panel-head"><h2>Matching legs</h2><button className="btn primary" onClick={add} disabled={draft.datasets.length < 1}>Add leg</button></div>
        <p className="muted">A leg compares a left source with one or more others. Later legs can take the unmatched records of earlier legs, for example switch items missing in core banking checked against the scheme file.</p>
        {draft.datasets.length < 1 && <div className="notice info">Add data sources first.</div>}
      </div>
      {legs.map((l, i) => (
        <div className="item" key={i}>
          <div className="item-head" onClick={() => setOpen(open === i ? -1 : i)}>
            <span className="name">{l.name}</span><span className="muted small">{l.left} ⇄ {[l.right, ...(l.additional_sources || []).map((x: any) => x.dataset || x.name)].join(" + ")} · {l.direction}</span><span className="spacer" />
            <button className="btn ghost sm" onClick={(e) => { e.stopPropagation(); if (confirm(`Remove ${l.name}?`)) set({ legs: del(legs, i) }); }}>Remove</button>
          </div>
          {open === i && <div className="item-body"><LegEditor l={l} onChange={(x: any) => set({ legs: upd(legs, i, x) })} sources={sourcesBefore(i)} sourceColumns={sourceColumns} cat={cat} /></div>}
        </div>
      ))}
    </>
  );
}

function KeyRows({ keys, onChange, lcols, rcols, allowEmpty, leftLabel = "Left column", rightLabel = "Right column" }: any) {
  return (
    <>
      {keys.map((k: any, i: number) => (
        <div key={i} className="rowedit" style={{ gridTemplateColumns: "1fr 1fr auto auto auto" }}>
          <Field label={i === 0 ? leftLabel : undefined}><Combo value={k.left || ""} options={lcols} onChange={(v) => onChange(upd(keys, i, { ...k, left: v }))} placeholder="rrn" /></Field>
          <Field label={i === 0 ? rightLabel : undefined}><Combo value={k.right || ""} options={rcols} onChange={(v) => onChange(upd(keys, i, { ...k, right: v }))} placeholder="ref_no" /></Field>
          <label className="check small"><input type="checkbox" checked={!!k.case_insensitive} onChange={(e) => onChange(upd(keys, i, { ...k, case_insensitive: e.target.checked }))} />Ignore case</label>
          <select value={k.cast || ""} onChange={(e) => onChange(upd(keys, i, { ...k, cast: e.target.value || undefined }))} aria-label="Compare as">
            <option value="">As text</option><option value="bigint">As number</option><option value="decimal(18,2)">As amount</option><option value="date">As date</option></select>
          <button className="btn ghost sm" onClick={() => onChange(del(keys, i))} disabled={keys.length === 1 && !allowEmpty}>Remove</button>
        </div>
      ))}
      <button className="btn sm" onClick={() => onChange([...keys, { left: "", right: "" }])}>Add key column (AND)</button>
    </>
  );
}

function CompareRows({ list, onChange, lcols, rcols, leftLabel = "Left column", rightLabel = "Right column" }: any) {
  const [testing, setTesting] = useState<number>(-1);
  const u = (i: number, p: any) => onChange(upd(list, i, { ...list[i], ...p }));
  const num = (v: string) => (v === "" ? undefined : Number(v));
  return (
    <>
      {list.map((f: any, i: number) => (
        <React.Fragment key={i}>
          <div className="rowedit" style={{ gridTemplateColumns: "130px 1fr 1fr 120px 150px 110px auto" }}>
            <Field label={i === 0 ? "Name" : undefined}><input value={f.name || ""} placeholder={f.left} onChange={(e) => u(i, { name: ident(e.target.value) || undefined })} /></Field>
            <Field label={i === 0 ? leftLabel : undefined}><Combo value={f.left || ""} options={lcols} onChange={(v) => u(i, { left: v })} /></Field>
            <Field label={i === 0 ? rightLabel : undefined}><Combo value={f.right || ""} options={rcols} onChange={(v) => u(i, { right: v })} /></Field>
            <Field label={i === 0 ? "Compare as" : undefined}><select value={f.type || "string"} onChange={(e) => u(i, { type: e.target.value })}>{COMPARE_TYPES.map((t) => <option key={t} value={t}>{t === "fuzzy" ? "fuzzy text" : t}</option>)}</select></Field>
            <Field label={i === 0 ? "Tolerance / method" : undefined}>{f.type === "numeric" ? <input type="number" step="any" value={f.tolerance ?? ""} placeholder="0.01" onChange={(e) => u(i, { tolerance: num(e.target.value) })} />
              : f.type === "timestamp" ? <input type="number" value={f.time_tolerance_seconds ?? ""} placeholder="seconds" onChange={(e) => u(i, { time_tolerance_seconds: num(e.target.value) })} />
              : f.type === "fuzzy" ? <select value={f.fuzzy_method || "token_set"} onChange={(e) => u(i, { fuzzy_method: e.target.value })}>{FUZZY_METHODS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}</select>
              : (f.type || "string") === "string" ? <label className="check small"><input type="checkbox" checked={!!f.case_insensitive} onChange={(e) => u(i, { case_insensitive: e.target.checked })} />Ignore case</label> : <span />}</Field>
            <Field label={i === 0 ? "Tolerance % / similarity" : undefined}>{f.type === "numeric" ? <input type="number" step="any" value={f.tolerance_pct ?? ""} placeholder="0.0001" onChange={(e) => u(i, { tolerance_pct: num(e.target.value) })} />
              : f.type === "fuzzy" ? <input type="number" min={0} max={1} step={0.05} value={f.fuzzy_threshold ?? 0.85} onChange={(e) => u(i, { fuzzy_threshold: num(e.target.value) })} aria-label="Similarity threshold" /> : <span />}</Field>
            <div className="row" style={{ flexWrap: "nowrap" }}>
              {f.type === "fuzzy" && <button className="btn ghost sm" onClick={() => setTesting(testing === i ? -1 : i)}>Try</button>}
              <button className="btn ghost sm" onClick={() => onChange(del(list, i))}>Remove</button>
            </div>
          </div>
          {f.type === "fuzzy" && testing === i && <div className="panel" style={{ padding: 10, margin: "4px 0 10px" }}><FuzzyTester method={f.fuzzy_method} threshold={f.fuzzy_threshold ?? 0.85} /></div>}
        </React.Fragment>
      ))}
    </>
  );
}

function SourceEditor({ s, onChange, onRemove, sources, lcols, sourceColumns }: any) {
  const c = (p: any) => onChange({ ...s, ...p });
  const scols = sourceColumns(s.dataset).map((x: Col) => ({ value: x.name, hint: x.type }));
  return (
    <div className="panel" style={{ padding: 12, marginBottom: 10 }}>
      <div className="form-grid">
        <Field label="Source name" required help="Used in status columns, e.g. status_gateway"><input value={s.name || ""} onChange={(e) => c({ name: ident(e.target.value) })} /></Field>
        <Field label="Data" required><Combo value={s.dataset || ""} options={sources} onChange={(v) => c({ dataset: v })} allowFree={false} /></Field>
        <Field label="Direction"><Seg value={s.direction || "both"} onChange={(direction) => c({ direction })} options={[{ value: "forward", label: "Forward" }, { value: "backward", label: "Backward" }, { value: "both", label: "Both ways" }]} /></Field>
        <Field label="Required"><label className="check small"><input type="checkbox" checked={s.required !== false} onChange={(e) => c({ required: e.target.checked })} />A record is fully matched only if it is found here too</label></Field>
      </div>
      <h3 style={{ marginTop: 10 }}>Match on</h3>
      <KeyRows keys={s.keys || []} onChange={(keys: any) => c({ keys })} lcols={lcols} rcols={scols} leftLabel="Left (anchor) column" rightLabel={`${s.name || "Source"} column`} />
      <Field label="Extra match condition (optional)"><input className="code" value={s.join_condition || ""} onChange={(e) => c({ join_condition: e.target.value || undefined })} placeholder="abs(datediff(l.txn_date, r.settle_date)) <= 2" /></Field>
      <h3 style={{ marginTop: 10 }}>Compare</h3>
      <CompareRows list={s.compare || []} onChange={(compare: any) => c({ compare })} lcols={lcols} rcols={scols} rightLabel={`${s.name || "Source"} column`} />
      <button className="btn sm" onClick={() => c({ compare: [...(s.compare || []), { left: "", right: "", type: "string" }] })}>Add field to compare</button>
      <div className="form-grid" style={{ marginTop: 10 }}>
        <Field label="Filter on this source"><input className="code" value={s.filter || ""} onChange={(e) => c({ filter: e.target.value || undefined })} placeholder="status = 'SETTLED'" /></Field>
        <Field label="Only expect these anchor records here" help="Others show NOT_APPLICABLE for this source"><input className="code" value={s.anchor_filter || ""} onChange={(e) => c({ anchor_filter: e.target.value || undefined })} placeholder="channel = 'CARD'" /></Field>
        <Field label="Amount column"><Combo value={s.amount || ""} options={scols} onChange={(v) => c({ amount: v || undefined })} /></Field>
      </div>
      <div className="row"><span className="spacer" /><button className="btn ghost sm" onClick={onRemove}>Remove source</button></div>
    </div>
  );
}

function LegEditor({ l, onChange, sources, sourceColumns, cat }: any) {
  const c = (p: any) => onChange({ ...l, ...p });
  const lcols = sourceColumns(l.left).map((x: Col) => ({ value: x.name, hint: x.type }));
  const rcols = sourceColumns(l.right).map((x: Col) => ({ value: x.name, hint: x.type }));
  const cmpNames = (l.compare || []).map((x: any) => x.name || x.left).filter(Boolean);
  const outCols = useMemo(() => [
    "exception_type", "match_rule", "mismatch_fields", ...(l.keys || []).filter((k: any) => k.left).map((k: any) => `key_${k.left}`),
    ...sourceColumns(l.left).map((x: Col) => `left_${x.name}`), ...sourceColumns(l.right).map((x: Col) => `right_${x.name}`),
  ], [l.left, l.right, JSON.stringify(l.keys)]); // eslint-disable-line
  const out = l.output || {};
  return (
    <div className="stack">
      <div className="form-grid">
        <Field label="Leg name" required><input value={l.name} onChange={(e) => c({ name: ident(e.target.value) })} /></Field>
        <Field label="Left side" required><Combo value={l.left} options={sources} onChange={(v) => c({ left: v })} allowFree={false} /></Field>
        <Field label="Right side" required><Combo value={l.right} options={sources} onChange={(v) => c({ right: v })} allowFree={false} /></Field>
        <Field label="Direction" help={l.direction === "forward" ? "Report left records missing on the right" : l.direction === "backward" ? "Report right records missing on the left" : "Report both"}>
          <Seg value={l.direction || "both"} onChange={(direction) => c({ direction })} options={[{ value: "forward", label: "Forward" }, { value: "backward", label: "Backward" }, { value: "both", label: "Both ways" }]} />
        </Field>
      </div>
      {!lcols.length && l.left && <div className="notice warn">No columns known for {l.left} yet. Open it under Data sources so columns load, or type column names.</div>}

      <div className="sub"><h3>Match records when ALL of these agree</h3>
        <KeyRows keys={l.keys || []} onChange={(keys: any) => c({ keys })} lcols={lcols} rcols={rcols} />
        <Field label="Extra match condition (optional)" help="Any SQL logic over l.<column> and r.<column>: AND, OR, NOT, abs(), datediff(), BETWEEN …">
          <textarea className="code" rows={2} value={l.join_condition || ""} onChange={(e) => c({ join_condition: e.target.value })} placeholder="abs(datediff(l.txn_date, r.value_date)) <= 1" />
        </Field>
      </div>

      <div className="sub"><h3>OR, for records still unmatched, try these rules in order</h3>
        {(l.match_rules || []).map((r: any, i: number) => (
          <div key={i} className="panel" style={{ padding: 12, marginBottom: 10 }}>
            <div className="row" style={{ marginBottom: 8 }}>
              <input style={{ maxWidth: 260 }} value={r.name} onChange={(e) => c({ match_rules: upd(l.match_rules, i, { ...r, name: ident(e.target.value) }) })} aria-label="Rule name" />
              <span className="spacer" /><button className="btn ghost sm" onClick={() => c({ match_rules: del(l.match_rules, i) })}>Remove rule</button>
            </div>
            <KeyRows keys={r.keys || []} allowEmpty onChange={(keys: any) => c({ match_rules: upd(l.match_rules, i, { ...r, keys }) })} lcols={lcols} rcols={rcols} />
            <Field label="Rule condition" help={<>SQL over l.&lt;column&gt; and r.&lt;column&gt;. For fuzzy matching use <code>fuzzy_score(l.narration, r.description) &gt;= 0.8</code></>}>
              <input className="code" value={r.condition || ""} onChange={(e) => c({ match_rules: upd(l.match_rules, i, { ...r, condition: e.target.value }) })} placeholder="abs(datediff(l.txn_date, r.value_date)) <= 3 AND fuzzy_score(l.description, r.narrative) >= 0.7" />
            </Field>
            <label className="check small" style={{ marginTop: 6 }}><input type="checkbox" checked={!!r.best_match} onChange={(e) => c({ match_rules: upd(l.match_rules, i, { ...r, best_match: e.target.checked }) })} />
              When several records qualify, pair each with its closest one (highest fuzzy score) instead of skipping it</label>
            {r.best_match && <Field label="Rank candidates by (optional)" help="Default: the fuzzy_score terms in the condition"><input className="code" value={r.score || ""} onChange={(e) => c({ match_rules: upd(l.match_rules, i, { ...r, score: e.target.value || undefined }) })} placeholder="fuzzy_score(l.description, r.narrative)" /></Field>}
          </div>
        ))}
        <button className="btn sm" onClick={() => c({ match_rules: [...(l.match_rules || []), { name: `rule_${(l.match_rules || []).length + 1}`, keys: [{ left: "", right: "" }] }] })}>Add fallback rule (OR)</button>
      </div>

      <div className="sub"><h3>Compare these fields on matched records</h3>
        <CompareRows list={l.compare || []} onChange={(compare: any) => c({ compare })} lcols={lcols} rcols={rcols} />
        <button className="btn sm" onClick={() => c({ compare: [...(l.compare || []), { left: "", right: "", type: "string" }] })}>Add field to compare</button>
        {cmpNames.length > 1 && (
          <Field label="Treat as matched when" help="Combine field names with AND, OR, NOT and brackets. Empty means every field must agree.">
            <input className="code" value={l.compare_logic || ""} onChange={(e) => c({ compare_logic: e.target.value })} placeholder={cmpNames.join(" AND ")} />
            <div className="chips" style={{ marginTop: 6 }}>{[...cmpNames, "AND", "OR", "NOT", "(", ")"].map((n) => <span key={n} className="chip click" onClick={() => c({ compare_logic: `${(l.compare_logic || "").trim()} ${n}`.trim() })}>{n}</span>)}</div>
          </Field>
        )}
      </div>

      <div className="sub"><h3>More sources for the same left records</h3>
        <p className="muted small">Compare the left (anchor) records with more than one source in this leg, for example the bank statement against the ledger and the payment gateway. Each source has its own keys and checks; the consolidated result shows every left record's status in each source.</p>
        {(l.additional_sources || []).map((s0: any, i: number) => (
          <SourceEditor key={i} s={s0} sources={sources} lcols={lcols} sourceColumns={sourceColumns}
            onChange={(x: any) => c({ additional_sources: upd(l.additional_sources, i, x) })}
            onRemove={() => c({ additional_sources: del(l.additional_sources, i) })} />
        ))}
        <button className="btn sm" onClick={() => c({ additional_sources: [...(l.additional_sources || []), { name: `source_${(l.additional_sources || []).length + 3}`, dataset: "", keys: [{ left: "", right: "" }], direction: "both", required: true }] })}>Add another source</button>
        {(l.additional_sources || []).length > 0 && (
          <Field label="Name of the right source in the consolidated result"><input value={l.right_name || ""} placeholder={l.right} onChange={(e) => c({ right_name: ident(e.target.value) || undefined })} /></Field>
        )}
      </div>

      <details className="sub"><summary><b>Duplicates, amounts and performance</b></summary>
        <div className="form-grid" style={{ marginTop: 12 }}>
          <Field label="Duplicate keys"><select value={l.duplicates || "flag"} onChange={(e) => c({ duplicates: e.target.value })}>
            <option value="flag">Report as exceptions</option><option value="first">Keep first, report the rest</option><option value="allow">Allow (many-to-many)</option></select></Field>
          <Field label="Left amount column"><Combo value={l.amount_left || ""} options={lcols} onChange={(v) => c({ amount_left: v })} /></Field>
          <Field label="Right amount column"><Combo value={l.amount_right || ""} options={rcols} onChange={(v) => c({ amount_right: v })} /></Field>
          <Field label="Left filter"><input className="code" value={l.left_filter || ""} onChange={(e) => c({ left_filter: e.target.value })} /></Field>
          <Field label="Right filter"><input className="code" value={l.right_filter || ""} onChange={(e) => c({ right_filter: e.target.value })} /></Field>
          <Field label="Join partitions" help="Co-partition both sides by key"><input type="number" value={l.partitions ?? ""} onChange={(e) => c({ partitions: e.target.value ? Number(e.target.value) : undefined })} /></Field>
          <Field label="Broadcast small side"><select value={l.broadcast || "auto"} onChange={(e) => c({ broadcast: e.target.value })}><option value="auto">Automatic</option><option value="left">Left</option><option value="right">Right</option><option value="none">Never</option></select></Field>
        </div>
      </details>

      <div className="sub"><h3>Exception output</h3>
        <Field label="Columns to show in exceptions" help="Pick columns, or type an expression such as right_amount - left_amount AS difference">
          <TagInput value={out.columns || []} onChange={(columns) => c({ output: { ...out, columns } })} suggestions={outCols} placeholder="All columns" />
        </Field>
        <label className="check small" style={{ marginTop: 8 }}><input type="checkbox" checked={out.include_meta !== false} onChange={(e) => c({ output: { ...out, include_meta: e.target.checked } })} />Include recon, run, leg, date and exception type</label>
        {[...SINK_CATEGORIES, ...((l.additional_sources || []).length ? CONSOLIDATED_SINKS : [])].map((cat0) => (
          <SinkSlot key={cat0.k} label={cat0.label} value={out[cat0.k]} cat={cat} onChange={(s: any) => c({ output: { ...out, [cat0.k]: s } })} leg={l.name} />
        ))}
      </div>
    </div>
  );
}

export function SinkSlot({ label, value, onChange, cat, leg }: any) {
  if (!value) return <div className="row" style={{ marginTop: 8 }}><span>{label}</span><span className="muted small">not written</span><span className="spacer" />
    <button className="btn sm" onClick={() => onChange({ connector: "file", format: "parquet", mode: "overwrite", path: `exceptions/{{ recon_id }}/${leg ? "{{ leg }}/" : ""}dt={{ file_tag }}/run_id={{ run_id }}` })}>Write {label.toLowerCase()}</button></div>;
  return <div className="panel" style={{ padding: 12, marginTop: 8 }}>
    <div className="row" style={{ marginBottom: 8 }}><b>{label}</b><span className="spacer" /><button className="btn ghost sm" onClick={() => onChange(undefined)}>Don't write</button></div>
    <SinkEditor s={value} onChange={onChange} cat={cat} />
  </div>;
}

const SINK_CONN_TYPES: Record<string, string[]> = {
  jdbc: ["postgres", "mysql", "sqlserver", "oracle", "db2", "sqlite", "jdbc"], s3: ["s3"], storagegrid: ["storagegrid"], minio: ["minio"],
  azure: ["azure"], gcs: ["gcs"], hdfs: ["hdfs"], file: ["local"], kafka: ["kafka"], mongodb: ["mongodb"],
};
export function SinkEditor({ s, onChange, cat }: any) {
  const c = (p: any) => onChange({ ...s, ...p });
  const types = SINK_CONN_TYPES[s.connector];
  const fileLike = ["s3", "storagegrid", "minio", "azure", "gcs", "hdfs", "file", "spark_format"].includes(s.connector);
  return (
    <div className="form-grid">
      <Field label="Write to"><select value={s.connector} onChange={(e) => c({ connector: e.target.value, connection: undefined })}>
        {cat.sink_connectors.map((x: string) => <option key={x} value={x}>{({ jdbc: "Database table", s3: "Amazon S3", storagegrid: "NetApp StorageGRID", minio: "MinIO / S3-compatible", azure: "Azure Blob / ADLS", gcs: "Google Cloud Storage", hdfs: "HDFS", file: "Local / NFS folder", table: "Hive / catalog table", kafka: "Kafka topic", tempview: "Temp view", console: "Console (testing)", spark_format: "Other Spark format", custom: "Custom plugin" } as any)[x] || x}</option>)}</select></Field>
      {types && <Field label="Connection" className="wide"><ConnectionPicker types={types} value={s.connection} onChange={(n) => c({ connection: n || undefined })} /></Field>}
      {fileLike && <>
        <Field label="Path" className="wide" help="Include {{ run_id }} so a resumed run overwrites its own output"><input className="code" value={s.path || ""} onChange={(e) => c({ path: e.target.value })} /></Field>
        {s.connector !== "file" && s.connector !== "hdfs" && <Field label="Bucket / container (optional)"><input value={s.bucket || ""} onChange={(e) => c({ bucket: e.target.value })} /></Field>}
        <Field label="Format"><select value={s.format || "parquet"} onChange={(e) => c({ format: e.target.value })}>{["parquet", "csv", "json", "orc", "delta", "avro"].map((f) => <option key={f}>{f}</option>)}</select></Field>
        <Field label="Single file"><select value={s.coalesce ? "1" : ""} onChange={(e) => c({ coalesce: e.target.value ? 1 : undefined })}><option value="">No (parallel)</option><option value="1">Yes</option></select></Field>
      </>}
      {["jdbc", "table", "mongodb"].includes(s.connector) && <Field label={s.connector === "mongodb" ? "Collection" : "Table"} required><input className="code" value={s.table || ""} onChange={(e) => c({ table: e.target.value })} placeholder="recon.exceptions" /></Field>}
      {s.connector === "jdbc" && <Field label="Before writing, run (idempotency)" className="wide" help="e.g. DELETE FROM recon.exceptions WHERE run_id = '{{ run_id }}'">
        <input className="code" value={(s.pre_actions || [])[0] || ""} onChange={(e) => c({ pre_actions: e.target.value ? [e.target.value] : undefined })} /></Field>}
      {s.connector === "kafka" && <Field label="Topic"><input value={s.topic || ""} onChange={(e) => c({ topic: e.target.value })} /></Field>}
      {s.connector === "tempview" && <Field label="View name"><input value={s.tempview || ""} onChange={(e) => c({ tempview: e.target.value })} /></Field>}
      <Field label="Mode"><select value={s.mode || "append"} onChange={(e) => c({ mode: e.target.value })}>{["append", "overwrite", "ignore", "error"].map((m) => <option key={m}>{m}</option>)}</select></Field>
    </div>
  );
}

// ============================================================ step: outputs (notify / alerts / metrics)
function Outputs({ draft, set, cat }: any) {
  const n = draft.notifications || {};
  const a = draft.alerts || {};
  const sn = (p: any) => set({ notifications: { ...n, ...p } });
  const sa = (p: any) => set({ alerts: { ...a, ...p } });
  const num = (v: string) => (v === "" ? undefined : Number(v));
  return (
    <>
      <div className="panel">
        <h2>Email at the end of each run</h2>
        <div className="form-grid">
          {[["always", "Always"], ["on_success", "When it succeeds"], ["on_failure", "When it fails"], ["on_alert", "When an alert is raised"], ["cc", "Copy (cc)"]].map(([k, label]) => (
            <Field key={k} label={label}><TagInput value={n[k] || []} onChange={(v) => sn({ [k]: v })} placeholder="name@dataforgenigeria.com" /></Field>
          ))}
          <Field label="Subject" className="wide"><input className="code" value={n.subject || ""} onChange={(e) => sn({ subject: e.target.value })} placeholder="[Reconix][{{ status }}] {{ recon_name }} - {{ business_date }}" /></Field>
          <label className="check"><input type="checkbox" checked={n.attach_exception_sample !== false} onChange={(e) => sn({ attach_exception_sample: e.target.checked })} />Attach a sample of exceptions (CSV)</label>
          <label className="check"><input type="checkbox" checked={n.include_ai_report !== false} onChange={(e) => sn({ include_ai_report: e.target.checked })} />Include the AI run report</label>
        </div>
      </div>
      <div className="panel">
        <h2>Alerts</h2>
        <div className="form-grid">
          <Field label="Lowest acceptable match rate (%)"><input type="number" step="any" value={a.min_match_rate !== undefined ? a.min_match_rate * 100 : ""} onChange={(e) => sa({ min_match_rate: e.target.value === "" ? undefined : Number(e.target.value) / 100 })} placeholder="99" /></Field>
          <Field label="Most exceptions per leg"><input type="number" value={a.max_exceptions ?? ""} onChange={(e) => sa({ max_exceptions: num(e.target.value) })} /></Field>
          <Field label="Highest exception rate (%)"><input type="number" step="any" value={a.max_exception_rate !== undefined ? a.max_exception_rate * 100 : ""} onChange={(e) => sa({ max_exception_rate: e.target.value === "" ? undefined : Number(e.target.value) / 100 })} /></Field>
          <Field label="Longest run (minutes)"><input type="number" value={a.max_duration_minutes ?? ""} onChange={(e) => sa({ max_duration_minutes: num(e.target.value) })} /></Field>
          <Field label="Unusual-value sensitivity (z-score)" help="Compares each run with recent history; 3 is a good start"><input type="number" step="any" value={a.anomaly_zscore ?? 3} onChange={(e) => sa({ anomaly_zscore: num(e.target.value) })} /></Field>
        </div>
      </div>
      <div className="panel">
        <h2>Metrics table</h2>
        <p className="muted">Optionally write one row per leg per run (counts, rates, duration) for BI dashboards.</p>
        {draft.metrics_sink ? <><SinkEditor s={draft.metrics_sink} onChange={(metrics_sink: any) => set({ metrics_sink })} cat={cat} />
          <button className="btn ghost sm" style={{ marginTop: 8 }} onClick={() => set({ metrics_sink: undefined })}>Don't write metrics</button></>
          : <button className="btn sm" onClick={() => set({ metrics_sink: { connector: "jdbc", table: "recon.run_metrics", mode: "append" } })}>Write run metrics</button>}
      </div>
    </>
  );
}

// ============================================================ step: execution
function Execution({ draft, set }: any) {
  const ex = draft.execution || {};
  const se = (p: any) => set({ execution: clean({ ...ex, ...p }) });
  return (
    <>
      <div className="panel">
        <h2>Where runs start</h2>
        <div className="form-grid">
          <Field label="Launch mode" help="Platform default unless set here">
            <select value={ex.launch_mode || ""} onChange={(e) => se({ launch_mode: e.target.value || undefined })}>
              <option value="">Platform default</option><option value="python">Worker starts the Spark driver</option><option value="spark-submit">spark-submit on the worker</option><option value="ssh">SSH into the Spark master node</option></select></Field>
          {ex.launch_mode === "ssh" && <>
            <Field label="Master / edge hosts" help="First reachable host is used"><TagInput value={ex.ssh_hosts || []} onChange={(ssh_hosts) => se({ ssh_hosts })} placeholder="spark-master-1" /></Field>
            <Field label="SSH user"><input value={ex.ssh_user || ""} onChange={(e) => se({ ssh_user: e.target.value })} placeholder="sparkops" /></Field>
            <Field label="Remote env file"><input className="code" value={ex.remote_env_file || ""} onChange={(e) => se({ remote_env_file: e.target.value })} placeholder="/etc/reconix/reconix.env" /></Field>
            <label className="check"><input type="checkbox" checked={!!ex.detach} onChange={(e) => se({ detach: e.target.checked })} />Keep running if the SSH session drops</label>
          </>}
        </div>
      </div>
      <div className="panel">
        <h2>Spark settings for this recon</h2>
        <KeyValues value={draft.spark_conf || {}} onChange={(spark_conf) => set({ spark_conf })} keyOptions={["spark.sql.shuffle.partitions", "spark.executor.memory", "spark.executor.cores", "spark.cores.max", "spark.sql.adaptive.skewJoin.skewedPartitionThresholdInBytes", "spark.sql.ansi.enabled"]} />
        <hr className="rule" />
        <h3>Resume</h3>
        <label className="check"><input type="checkbox" checked={draft.resume?.checkpoint_datasets !== false} onChange={(e) => set({ resume: { ...(draft.resume || {}), checkpoint_datasets: e.target.checked } })} />Save sources after reading, so a resumed run does not read them again</label><br />
        <label className="check"><input type="checkbox" checked={draft.resume?.checkpoint_legs !== false} onChange={(e) => set({ resume: { ...(draft.resume || {}), checkpoint_legs: e.target.checked } })} />Save leg results, so a resumed run does not match again</label>
      </div>
    </>
  );
}

// ============================================================ step: review
function Review({ draft, editing, validation, setValidation, saved, setSaved }: any) {
  const toast = useToast();
  const nav = useNavigate();
  const [busy, setBusy] = useState("");
  const [view, setView] = useState<"summary" | "yaml" | "sql">("summary");
  const cfg = useMemo(() => clean(draft), [draft]);
  const validate = async () => {
    setBusy("validate");
    try { const r = await api.validate(cfg); setValidation({ ok: true, ...r }); }
    catch (e: any) { setValidation({ ok: false, message: e.detail?.message || errText(e), errors: e.detail?.errors || [] }); }
    finally { setBusy(""); }
  };
  useEffect(() => { validate(); }, []); // eslint-disable-line
  const save = async () => {
    setBusy("save");
    try {
      const r = editing ? await api.updateRecon(cfg.recon_id, cfg, cfg.version_comment) : await api.createRecon(cfg);
      setSaved(r);
      toast(`${r.recon_id} saved as version ${r.current_version}`);
    } catch (e: any) { toast(errText(e), true); setValidation({ ok: false, message: e.detail?.message || errText(e), errors: e.detail?.errors || [] }); }
    finally { setBusy(""); }
  };
  if (saved) return <SavedNext recon={saved} params={draft.parameters || {}} />;
  return (
    <>
      <div className="panel">
        <div className="panel-head"><h2>Review</h2>
          <div className="row"><button className="btn" onClick={validate} disabled={!!busy}>{busy === "validate" && <Spinner />}Check configuration</button>
            <button className="btn primary" onClick={save} disabled={!!busy || validation?.ok === false}>{busy === "save" && <Spinner />}{editing ? "Save new version" : "Save reconciliation"}</button></div></div>
        {validation && (validation.ok ? <div className="notice ok">Configuration is valid. Stages run in this order: {validation.stage_order.join(" → ")}</div>
          : <div className="notice bad"><b>{validation.message}</b>{validation.errors?.map((e: any, i: number) => <div key={i}>{e.loc}: {e.msg}</div>)}</div>)}
      </div>
      <div className="panel">
        <div className="tabs" role="tablist">{[["summary", "Summary"], ["sql", "Resolved queries & paths"], ["yaml", "YAML"]].map(([k, l]) => <button key={k} className={view === k ? "on" : ""} onClick={() => setView(k as any)}>{l}</button>)}</div>
        {view === "summary" && (
          <table className="t"><tbody>
            <tr><td style={{ width: 200 }}>Recon</td><td>{cfg.name} <span className="muted">({cfg.recon_id})</span></td></tr>
            <tr><td>Sources</td><td>{(cfg.datasets || []).map((d: any) => <div key={d.name}><b>{d.name}</b> <span className="muted">{d.connector}{d.connection ? ` · ${d.connection}` : ""} · {d.table || d.path || d.topic || (d.query ? "SQL query" : "")}</span></div>)}</td></tr>
            <tr><td>Legs</td><td>{(cfg.legs || []).map((l: any) => <div key={l.name}><b>{l.name}</b> <span className="muted">{l.left} ⇄ {l.right} · {l.direction} · keys {l.keys?.map((k: any) => `${k.left}=${k.right}`).join(" AND ")}{l.match_rules?.length ? ` · ${l.match_rules.length} fallback rule(s)` : ""} · {l.compare?.length || 0} compared fields</span></div>)}</td></tr>
            <tr><td>Emails</td><td>{[...(cfg.notifications?.always || []), ...(cfg.notifications?.on_failure || [])].join(", ") || <span className="muted">none</span>}</td></tr>
          </tbody></table>
        )}
        {view === "sql" && (validation?.ok ? (
          <div className="stack">{Object.entries(validation.preview.datasets).map(([k, v]: any) => <div key={k}><h3>{k}</h3><pre className="code">{v.query || v.path || v.table || JSON.stringify(v, null, 2)}</pre></div>)}
            {Object.entries(validation.preview.sinks).map(([k, v]: any) => <div key={k}><h3>{k}</h3><pre className="code">{v.path || v.table || JSON.stringify(v, null, 2)}</pre></div>)}</div>
        ) : <p className="muted">Fix the configuration to see resolved queries.</p>)}
        {view === "yaml" && <pre className="code">{yaml.dump(cfg, { lineWidth: 120, noRefs: true })}</pre>}
      </div>
    </>
  );
}

function SavedNext({ recon, params }: any) {
  const toast = useToast();
  const nav = useNavigate();
  const [p, setP] = useState<Record<string, any>>(Object.fromEntries(Object.keys(params).map((k) => [k, ""])));
  const run = async () => {
    try { const r = await api.trigger(recon.recon_id, clean(p)); toast("Run queued"); nav(`/runs/${r.run_id}`); } catch (e) { toast(errText(e), true); }
  };
  return (
    <div className="panel">
      <div className="notice ok" style={{ marginBottom: 16 }}>{recon.name} is saved (version {recon.current_version}).</div>
      <h2>Run it now</h2>
      <p className="muted">Leave a parameter empty to use its default.</p>
      <div className="form-grid">{Object.keys(p).map((k) => <Field key={k} label={k}><input value={p[k]} placeholder={String(params[k])} onChange={(e) => setP({ ...p, [k]: e.target.value })} /></Field>)}</div>
      <div className="row" style={{ marginTop: 14 }}>
        <button className="btn primary" onClick={run}>Run now</button>
        <Link className="btn" to={`/recons/${recon.recon_id}?tab=schedules`}>Add a schedule</Link>
        <Link className="btn ghost" to={`/recons/${recon.recon_id}`}>Open reconciliation</Link>
      </div>
    </div>
  );
}
