import React, { useEffect, useState } from "react";
import { api } from "../lib/api";
import { ConnectionPicker } from "./connections";
import { Field, Modal, Seg, Spinner, TagInput, errText, fmtNum } from "./ui";

const STATEMENT_EXT = /\.(pdf|docx|sta|mt940|940|ofx|qfx|xml)$/i;
const FILE_STORE_TYPES = ["s3", "storagegrid", "minio", "azure", "gcs", "hdfs", "local"];

// ------------------------------------------------------------------ statement reading options and filters
export function StatementOptions({ value, onChange, compact }: { value: any; onChange: (v: any) => void; compact?: boolean }) {
  const v = value || {};
  const c = (p: any) => onChange({ ...v, ...p });
  const num = (x: string) => (x === "" ? undefined : Number(x));
  return (
    <div className="stack">
      <div className="form-grid">
        <Field label="Keep transactions from" help="Date or variable, e.g. {{ business_date }}"><input className="code" value={v.date_from || ""} onChange={(e) => c({ date_from: e.target.value || undefined })} placeholder="2026-11-01" /></Field>
        <Field label="to"><input className="code" value={v.date_to || ""} onChange={(e) => c({ date_to: e.target.value || undefined })} placeholder="2026-11-30" /></Field>
        <Field label="Money in or out">
          <Seg value={v.direction || "both"} onChange={(direction) => c({ direction })} options={[{ value: "both", label: "Both" }, { value: "credit", label: "Credits" }, { value: "debit", label: "Debits" }]} />
        </Field>
        <Field label="Amount from"><input type="number" step="any" value={v.min_amount ?? ""} onChange={(e) => c({ min_amount: num(e.target.value) })} placeholder="0" /></Field>
        <Field label="Amount to"><input type="number" step="any" value={v.max_amount ?? ""} onChange={(e) => c({ max_amount: num(e.target.value) })} placeholder="No limit" /></Field>
        <Field label="Only narrations containing" className="wide" help="Any of these words; start with re: for a pattern, e.g. re:NIP|TRF">
          <TagInput value={v.include || []} onChange={(include) => c({ include })} placeholder="TRF, NIP, re:INV\s?\d+" />
        </Field>
        <Field label="Leave out narrations containing" className="wide">
          <TagInput value={v.exclude || []} onChange={(exclude) => c({ exclude })} placeholder="CHARGES, SMS ALERT, VAT" />
        </Field>
        <Field label="Fuzzy search" className="wide" help="Keeps lines whose narration resembles this text: any word order, typos and abbreviations (TRF, PYMT, INV) allowed">
          <input value={v.search || ""} onChange={(e) => c({ search: e.target.value || undefined })} placeholder="kano agro invoice 1004" />
        </Field>
        {v.search && <Field label="How close (0 to 1)"><input type="number" min={0} max={1} step={0.05} value={v.search_threshold ?? 0.7} onChange={(e) => c({ search_threshold: num(e.target.value) })} /></Field>}
      </div>
      {!compact && (
        <details><summary className="small"><b>Reading options</b> <span className="muted">format, account, dates, layout</span></summary>
          <div className="form-grid" style={{ marginTop: 10 }}>
            <Field label="Statement format"><select value={v.format || "auto"} onChange={(e) => c({ format: e.target.value })}>
              {[["auto", "Detect"], ["pdf", "PDF"], ["docx", "Word"], ["csv", "CSV"], ["xlsx", "Excel"], ["mt940", "MT940"], ["camt053", "CAMT.053 XML"], ["ofx", "OFX / QFX"]].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
            <Field label="Account number"><input value={v.account || ""} onChange={(e) => c({ account: e.target.value || undefined })} placeholder="When the file does not say" /></Field>
            <Field label="Currency"><input value={v.currency || ""} onChange={(e) => c({ currency: e.target.value || undefined })} placeholder="NGN" /></Field>
            <Field label="Dates are written"><select value={v.day_first === false ? "md" : "dm"} onChange={(e) => c({ day_first: e.target.value === "dm" })}><option value="dm">Day first (03/04 = 3 April)</option><option value="md">Month first (03/04 = 4 March)</option></select></Field>
            <Field label="PDF pages"><input value={v.pages || ""} onChange={(e) => c({ pages: e.target.value || undefined })} placeholder="All, or 1-3,5" /></Field>
            <Field label="PDF password"><input type="password" value={v.password || ""} onChange={(e) => c({ password: e.target.value || undefined })} placeholder="{{ statement_password }}" /></Field>
            <Field label="Excel sheet"><input value={v.sheet || ""} onChange={(e) => c({ sheet: e.target.value || undefined })} placeholder="First sheet" /></Field>
            <Field label="Extra date patterns"><TagInput value={v.date_formats || []} onChange={(date_formats) => c({ date_formats })} placeholder="%d-%b-%y" /></Field>
            <Field label="Lines to ignore"><TagInput value={v.skip_patterns || []} onChange={(skip_patterns) => c({ skip_patterns })} placeholder="re:^Page" /></Field>
            <Field label="Custom line pattern" className="wide" help="Only for unusual layouts: a regex with named groups date, description, amount, debit, credit, balance, reference">
              <input className="code" value={v.line_pattern || ""} onChange={(e) => c({ line_pattern: e.target.value || undefined })} placeholder={"(?P<date>\\d{2}/\\d{2}/\\d{4})\\s+(?P<description>.+?)\\s+(?P<amount>[\\d,]+\\.\\d{2})\\s+(?P<balance>[\\d,]+\\.\\d{2})$"} />
            </Field>
          </div>
        </details>
      )}
    </div>
  );
}

const SHOW_COLS = ["txn_date", "description", "reference", "debit", "credit", "balance"];

export function TransactionsTable({ data }: { data: any }) {
  if (!data) return null;
  const rows: any[] = data.rows || [];
  const scored = rows.length && rows[0].search_score !== undefined;
  const s = data.summary;
  return (
    <div className="stack">
      {s && <div className="muted small">{s.files?.map((f: any) => `${f.file} (${f.format}): ${fmtNum(f.read)} lines read, ${fmtNum(f.kept)} kept`).join(" · ")}</div>}
      <div className="scroll-x" style={{ maxHeight: 340, overflow: "auto" }}>
        <table className="t">
          <thead><tr>{SHOW_COLS.map((c) => <th key={c} className={["debit", "credit", "balance"].includes(c) ? "num" : ""}>{c.replace("_", " ")}</th>)}{scored ? <th className="num">match</th> : null}</tr></thead>
          <tbody>{rows.slice(0, 200).map((r, i) => (
            <tr key={i}>{SHOW_COLS.map((c) => <td key={c} className={["debit", "credit", "balance"].includes(c) ? "num" : c === "description" ? "" : "small"}>{["debit", "credit", "balance"].includes(c) && r[c] ? fmtNum(r[c]) : r[c] ?? ""}</td>)}
              {scored ? <td className="num">{Math.round(r.search_score * 100)}%</td> : null}</tr>
          ))}</tbody>
        </table>
        {!rows.length && <div className="empty"><p>No transactions pass these filters.</p></div>}
      </div>
    </div>
  );
}

/** Preview a statement that is already stored (on the server or behind a connection) with the current filters. */
export function StoredStatementPreview({ d }: { d: any }) {
  const [data, setData] = useState<any>();
  const [err, setErr] = useState<string>();
  const [busy, setBusy] = useState(false);
  const path = Array.isArray(d.path) ? d.path[0] : d.path;
  const run = async () => {
    setBusy(true); setErr(undefined);
    try { setData(await api.previewStoredStatement({ connection: d.connection, bucket: d.bucket, path, statement: d.statement || {} })); }
    catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  if (!path || path.includes("{{") || path.endsWith("/")) return <p className="muted small">Preview works on a single file without variables; the run reads every file and applies the same filters.</p>;
  return (
    <div className="stack">
      <div className="row"><button className="btn sm" onClick={run} disabled={busy}>{busy ? "Reading…" : data ? "Refresh preview" : "Preview transactions"}</button>
        {busy && <Spinner />}<span className="muted small">Uses the filters and fuzzy search above</span></div>
      {err && <div className="notice bad">{err}</div>}
      <TransactionsTable data={data} />
    </div>
  );
}

// ------------------------------------------------------------------ upload a file as a source
export function UploadSourceModal({ onClose, onDone, existing }: { onClose: () => void; onDone: (dataset: any) => void; existing: string[] }) {
  const [opts, setOpts] = useState<any>();
  const [file, setFile] = useState<File>();
  const [isStatement, setIsStatement] = useState(false);
  const [dest, setDest] = useState<"server" | "connection" | "database">("server");
  const [conn, setConn] = useState<string>();
  const [bucket, setBucket] = useState("");
  const [folder, setFolder] = useState("");
  const [table, setTable] = useState("");
  const [mode, setMode] = useState("create");
  const [name, setName] = useState("");
  const [stmt, setStmt] = useState<any>({});
  const [preview, setPreview] = useState<any>();
  const [result, setResult] = useState<any>();
  const [err, setErr] = useState<string>();
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.uploadOptions().then(setOpts).catch((e) => setErr(errText(e))); }, []);
  const limitMb = dest === "server" ? opts?.server?.max_mb : opts?.max_mb;
  const tooBig = !!file && !!limitMb && file.size > limitMb * 1024 * 1024;
  const pick = (f?: File) => {
    setFile(f); setResult(undefined); setPreview(undefined); setErr(undefined);
    if (!f) return;
    const st = STATEMENT_EXT.test(f.name);
    setIsStatement(st);
    if (st && dest === "database") setDest("server");
    const base = f.name.replace(/\.[^.]+$/, "").toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "");
    let n = /^[a-z_]/.test(base) ? base : `src_${base}`;
    while (existing.includes(n)) n = `${n}_2`;
    setName(n.slice(0, 60));
    if (!table) setTable(n.slice(0, 60));
  };
  const runPreview = async () => {
    if (!file) return;
    setBusy(true); setErr(undefined);
    try { setPreview(await api.previewStatement(file, stmt)); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const upload = async () => {
    if (!file) return;
    setBusy(true); setErr(undefined);
    try {
      const r: any = await api.upload(file, {
        destination: dest, connection: dest === "server" ? undefined : conn, bucket: bucket || undefined, folder: folder || undefined,
        table: dest === "database" ? table : undefined, mode: dest === "database" ? mode : undefined,
        kind: isStatement ? "statement" : "data", dataset_name: name || undefined, statement: isStatement ? stmt : undefined,
      });
      setResult(r);
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const canUpload = !!file && !tooBig && (dest === "server" || !!conn) && (dest !== "database" || !!table) && !!name;
  const where = result?.stored?.destination === "database" ? `table ${result.stored.table} (${fmtNum(result.stored.rows_loaded)} rows)`
    : result?.stored?.uri || result?.stored?.path;

  return (
    <Modal title="Upload a file as a source" onClose={onClose} wide
      footer={result
        ? <><button className="btn" onClick={onClose}>Close</button><button className="btn primary" onClick={() => { onDone(result.dataset); onClose(); }}>Add “{result.dataset.name}” to this reconciliation</button></>
        : <><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!canUpload || busy} onClick={upload}>{busy ? "Uploading…" : "Upload"}</button></>}>
      <div className="stack">
        {!result && <>
          <label className={`dropzone ${file ? "has" : ""}`}
            onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); pick(e.dataTransfer.files?.[0]); }}>
            <input type="file" onChange={(e) => pick(e.target.files?.[0])} />
            {file ? <><b>{file.name}</b><span className="muted small">{fmtNum(Math.ceil(file.size / 1024))} KB</span></>
              : <><b>Choose a file or drop it here</b><span className="muted small">CSV, Excel, JSON, Parquet, ORC, Avro · or a bank statement: PDF, Word, CSV, Excel, MT940, CAMT.053, OFX</span></>}
          </label>
          {file && <label className="check"><input type="checkbox" checked={isStatement} onChange={(e) => { setIsStatement(e.target.checked); if (e.target.checked && dest === "database") setDest("server"); }} />This is a bank statement (read its transactions, with filters and fuzzy search)</label>}

          <Field label="Where should the file be kept?">
            <Seg value={dest} onChange={(v) => { setDest(v); setConn(undefined); }} options={[
              { value: "server", label: "Reconix server" },
              { value: "connection", label: "File storage" },
              ...(!isStatement ? [{ value: "database" as const, label: "Database table" }] : []),
            ]} />
          </Field>
          {dest === "server" && <p className="muted small">Kept in {opts?.server?.folder || "the upload folder"} on the Reconix server, up to {opts?.server?.max_mb ?? "…"} MB. When Spark runs on other machines this folder must be shared with them (NFS).</p>}
          {dest === "connection" && (
            <div className="form-grid">
              <Field label="Storage" required className="wide" help="S3, StorageGRID, MinIO, Azure, Google Cloud Storage, HDFS or a shared folder">
                <ConnectionPicker types={FILE_STORE_TYPES} value={conn} onChange={(n) => setConn(n || undefined)} />
              </Field>
              <Field label="Bucket / container" help="Empty: the connection's default"><input value={bucket} onChange={(e) => setBucket(e.target.value)} /></Field>
              <Field label="Folder"><input className="code" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="recon/inbound/2026-11" /></Field>
            </div>
          )}
          {dest === "database" && (
            <div className="form-grid">
              <Field label="Database" required className="wide"><ConnectionPicker types={["postgres", "mysql", "sqlserver", "oracle", "db2", "sqlite", "jdbc"]} value={conn} onChange={(n) => setConn(n || undefined)} /></Field>
              <Field label="Table" required help="name or schema.name"><input className="code" value={table} onChange={(e) => setTable(e.target.value)} /></Field>
              <Field label="If the table exists"><select value={mode} onChange={(e) => setMode(e.target.value)}><option value="create">Stop (create new only)</option><option value="replace">Replace it</option><option value="append">Add the rows</option></select></Field>
            </div>
          )}
          {file && tooBig && <div className="notice bad">This file is larger than the {limitMb} MB limit for this destination.</div>}
          {file && !tooBig && dest !== "server" && <p className="small muted">Limit for this destination: {limitMb ?? "…"} MB.</p>}
          <Field label="Source name" required help="How this file is called in matching legs and SQL"><input value={name} onChange={(e) => setName(e.target.value.replace(/[^A-Za-z0-9_]/g, "_"))} /></Field>

          {isStatement && file && (
            <div className="sub"><h3>Which transactions to read</h3>
              <StatementOptions value={stmt} onChange={setStmt} />
              <div className="row" style={{ marginTop: 10 }}><button className="btn sm" onClick={runPreview} disabled={busy}>Preview transactions</button>{busy && <Spinner />}</div>
              <TransactionsTable data={preview} />
            </div>
          )}
        </>}
        {err && <div className="notice bad">{err}</div>}
        {result && (
          <div className="stack">
            <div className="notice ok">Stored: <code>{where}</code></div>
            <UploadPreview result={result} />
          </div>
        )}
      </div>
    </Modal>
  );
}

function UploadPreview({ result }: { result: any }) {
  const pv = result.preview || {};
  if (result.kind === "statement") return <TransactionsTable data={pv} />;
  const cols: any[] = pv.columns || [];
  if (!cols.length) return <p className="muted small">{pv.note || "Columns are read when the source is opened."}</p>;
  return (
    <div className="scroll-x" style={{ maxHeight: 300, overflow: "auto" }}>
      <table className="t"><thead><tr>{cols.map((c) => <th key={c.name}>{c.name}<div className="muted small">{c.type}</div></th>)}</tr></thead>
        <tbody>{(pv.rows || []).map((r: any, i: number) => <tr key={i}>{cols.map((c) => <td key={c.name} className="small">{String(r[c.name] ?? "")}</td>)}</tr>)}</tbody></table>
    </div>
  );
}

// ------------------------------------------------------------------ fuzzy tester
export function FuzzyTester({ method, threshold }: { method?: string; threshold?: number }) {
  const [a, setA] = useState("TRF FRM EMEKA OKAFOR INVOICE 1007");
  const [b, setB] = useState("Emeka Okafor inv 1007");
  const [r, setR] = useState<any>();
  useEffect(() => { const t = setTimeout(() => api.fuzzyScore(a, b).then(setR).catch(() => {}), 300); return () => clearTimeout(t); }, [a, b]);
  const m = method || "token_set";
  const s = r?.[m];
  return (
    <div className="form-grid" style={{ alignItems: "end" }}>
      <Field label="Try a left value"><input value={a} onChange={(e) => setA(e.target.value)} /></Field>
      <Field label="and a right value"><input value={b} onChange={(e) => setB(e.target.value)} /></Field>
      <div className="small">{s === undefined ? <Spinner /> : <>Similarity <b>{Math.round(s * 100)}%</b>{threshold !== undefined && <> · {s >= threshold ? <span className="ok-text">agrees</span> : <span className="bad-text">differs</span>} at {Math.round(threshold * 100)}%</>}</>}</div>
    </div>
  );
}

export const COMPARE_TYPES = ["string", "numeric", "date", "timestamp", "boolean", "fuzzy"];
export const FUZZY_METHODS = [
  { value: "token_set", label: "Words in any order" },
  { value: "levenshtein", label: "Typos (edit distance)" },
  { value: "jaro_winkler", label: "Short names" },
  { value: "partial", label: "Text inside longer text" },
];
