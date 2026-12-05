import React, { useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import { Combo, Field, Modal, Spinner, errText, fmtNum, useToast } from "./ui";

// ------------------------------------------------------------------ catalog cache
let catalogPromise: Promise<any> | null = null;
export function useCatalog() {
  const [cat, setCat] = useState<any>();
  useEffect(() => {
    catalogPromise = catalogPromise || api.catalog();
    catalogPromise.then(setCat).catch(() => { catalogPromise = null; });
  }, []);
  return cat;
}
export const typeInfo = (cat: any, t: string) => cat?.connection_types?.find((x: any) => x.type === t);

// ------------------------------------------------------------------ dynamic connection form
const visible = (f: any, values: any, fields: any[]) =>
  !f.show_if || Object.entries(f.show_if).every(([k, v]) => (values[k] ?? fields.find((x: any) => x.name === k)?.default) === v);

export function ConnectionForm({ initial, fixedType, allowedTypes, onSaved, onCancel }: {
  initial?: any; fixedType?: string; allowedTypes?: string[]; onSaved: (c: any) => void; onCancel?: () => void;
}) {
  const cat = useCatalog();
  const toast = useToast();
  const editing = !!initial?.name;
  const [type, setType] = useState<string>(initial?.type || fixedType || allowedTypes?.[0] || "postgres");
  const [name, setName] = useState<string>(initial?.name || "");
  const [description, setDescription] = useState<string>(initial?.description || "");
  const [values, setValues] = useState<Record<string, any>>(initial?.values || {});
  const [test, setTest] = useState<any>();
  const [busy, setBusy] = useState<"" | "test" | "save">("");
  const info = typeInfo(cat, type);
  const fields: any[] = info?.fields || [];
  useEffect(() => { if (!editing) { setValues({}); setTest(undefined); } }, [type]); // eslint-disable-line
  const types = (cat?.connection_types || []).filter((t: any) => !allowedTypes || allowedTypes.includes(t.type));
  const groups = Array.from(new Set(types.map((t: any) => t.group))) as string[];
  const set = (k: string, v: any) => { setValues((x) => ({ ...x, [k]: v })); setTest(undefined); };
  const val = (f: any) => values[f.name] ?? f.default ?? (f.type === "bool" ? false : "");

  const doTest = async () => {
    setBusy("test");
    try { setTest(await api.testInline({ type, values: { ...defaults(), ...values }, name: editing ? initial.name : undefined })); }
    catch (e) { setTest({ ok: false, message: errText(e) }); }
    finally { setBusy(""); }
  };
  const defaults = () => Object.fromEntries(fields.filter((f) => f.default !== undefined).map((f) => [f.name, f.default]));
  const save = async () => {
    setBusy("save");
    try {
      const body = { values: { ...defaults(), ...values }, description };
      const c = editing ? await api.updateConnection(initial.name, body) : await api.createConnection({ name, type, ...body });
      toast(editing ? `Connection ${c.name} updated` : `Connection ${c.name} saved`);
      onSaved(c);
    } catch (e) { toast(errText(e), true); } finally { setBusy(""); }
  };
  if (!cat) return <Spinner />;
  return (
    <div className="stack">
      <div className="form-grid">
        <Field label="Connection type" required>
          <select value={type} disabled={editing || !!fixedType} onChange={(e) => setType(e.target.value)}>
            {groups.map((g) => <optgroup key={g} label={g}>{types.filter((t: any) => t.group === g).map((t: any) => <option key={t.type} value={t.type}>{t.label}</option>)}</optgroup>)}
          </select>
        </Field>
        <Field label="Name" required help="Used by recons to refer to this connection">
          <input value={name} disabled={editing} onChange={(e) => setName(e.target.value.replace(/\s/g, "_"))} placeholder="core_banking_db" />
        </Field>
        <Field label="Description" className="wide"><input value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
      </div>
      <div className="form-grid">
        {fields.filter((f) => visible(f, values, fields)).map((f) => (
          <Field key={f.name} label={f.label} required={f.required} help={f.help} className={f.type === "textarea" ? "wide" : ""}>
            {f.type === "select" ? (
              <select value={val(f)} onChange={(e) => set(f.name, e.target.value)}>{f.options.map((o: string) => <option key={o} value={o}>{o.replace(/_/g, " ")}</option>)}</select>
            ) : f.type === "bool" ? (
              <label className="check"><input type="checkbox" checked={!!val(f)} onChange={(e) => set(f.name, e.target.checked)} /> {val(f) ? "Yes" : "No"}</label>
            ) : f.type === "textarea" ? (
              <textarea className="code" value={val(f)} placeholder={f.secret && editing && initial?.secrets_set?.includes(f.name) ? "Stored — leave empty to keep" : f.placeholder} onChange={(e) => set(f.name, e.target.value)} />
            ) : (
              <input type={f.type === "password" ? "password" : f.type === "number" ? "number" : "text"} value={val(f)} autoComplete="off"
                placeholder={f.secret && editing && initial?.secrets_set?.includes(f.name) ? "Stored — leave empty to keep" : f.placeholder}
                onChange={(e) => set(f.name, f.type === "number" ? (e.target.value === "" ? "" : Number(e.target.value)) : e.target.value)} />
            )}
          </Field>
        ))}
      </div>
      {test && <div className={`notice ${test.ok ? "ok" : "bad"}`}>{test.ok ? "Connection works. " : "Connection failed. "}{test.message}{test.elapsed_ms !== undefined && test.ok ? ` (${test.elapsed_ms} ms)` : ""}</div>}
      <div className="row end">
        {onCancel && <button className="btn ghost" onClick={onCancel}>Cancel</button>}
        <button className="btn" onClick={doTest} disabled={!!busy}>{busy === "test" ? <Spinner /> : null}Test connection</button>
        <button className="btn primary" onClick={save} disabled={!!busy || (!editing && !name)}>{busy === "save" ? <Spinner /> : null}{editing ? "Save changes" : "Save connection"}</button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ pick a saved connection (or create one inline)
export function ConnectionPicker({ types, value, onChange }: { types: string[]; value?: string; onChange: (name: string, conn?: any) => void }) {
  const [list, setList] = useState<any[]>([]);
  const [creating, setCreating] = useState(false);
  const cat = useCatalog();
  const load = () => api.connections().then((l) => setList(l.filter((c: any) => !types.length || types.includes(c.type))));
  useEffect(() => { load(); }, [types.join(",")]); // eslint-disable-line
  return (
    <div className="row" style={{ flexWrap: "nowrap" }}>
      <select value={value || ""} onChange={(e) => onChange(e.target.value, list.find((c) => c.name === e.target.value))} style={{ flex: 1 }}>
        <option value="">Select a connection…</option>
        {list.map((c) => <option key={c.name} value={c.name}>{c.name} — {c.type_label}{c.last_test_ok === false ? " (last test failed)" : ""}</option>)}
      </select>
      <button type="button" className="btn" onClick={() => setCreating(true)}>New connection</button>
      {creating && (
        <Modal title="New connection" onClose={() => setCreating(false)} wide>
          <ConnectionForm allowedTypes={types.length ? types : undefined} onCancel={() => setCreating(false)}
            onSaved={(c) => { setCreating(false); load().then(() => onChange(c.name, c)); }} />
        </Modal>
      )}
      {!cat && <Spinner />}
    </div>
  );
}

// ------------------------------------------------------------------ discovery-backed dropdown
export function useDiscover(connection: string | undefined, action: string, ref: any, enabled = true) {
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();
  const key = JSON.stringify([connection, action, ref]);
  const load = async () => {
    if (!connection || !enabled) return;
    setLoading(true);
    setError(undefined);
    try {
      const r = await api.discover(connection, action, ref);
      setItems(r.items || r.columns || []);
    } catch (e) { setError(errText(e)); setItems([]); } finally { setLoading(false); }
  };
  useEffect(() => { setItems([]); load(); }, [key, enabled]); // eslint-disable-line
  return { items, loading, error, reload: load };
}

// database -> schema -> table for SQL connections
export function SqlTablePicker({ connection, connType, database, table, onChange }: {
  connection: string; connType: string; database?: string; table?: string; onChange: (database: string | undefined, table: string) => void;
}) {
  const cat = useCatalog();
  const actions: string[] = typeInfo(cat, connType)?.actions || [];
  const hasDb = actions.includes("databases") && connType !== "mysql";
  const [schema, setSchema] = useState<string>(() => (table || "").includes(".") ? table!.split(".").slice(0, -1).join(".") : "");
  const tbl = (table || "").split(".").pop() || "";
  const dbs = useDiscover(connection, "databases", {}, hasDb || connType === "mysql");
  const schemas = useDiscover(connection, "schemas", { database }, actions.includes("schemas") && connType !== "mysql");
  const tables = useDiscover(connection, "tables", { database, schema: connType === "mysql" ? (schema || database) : schema || undefined }, actions.includes("tables"));
  const setT = (s: string, t: string) => onChange(database, s ? `${s}.${t}` : t);
  return (
    <div className="form-grid">
      {(hasDb || connType === "mysql") && (
        <Field label={connType === "mysql" ? "Database" : "Database (optional)"} error={dbs.error} help={connType === "mysql" ? undefined : "Leave empty to use the connection's database"}>
          <Combo value={connType === "mysql" ? schema : database || ""} loading={dbs.loading} options={dbs.items.map((d) => d.name)}
            onChange={(v) => connType === "mysql" ? (setSchema(v), setT(v, tbl)) : onChange(v || undefined, table || "")} placeholder="Select database" />
        </Field>
      )}
      {connType !== "mysql" && actions.includes("schemas") && (
        <Field label="Schema" error={schemas.error}>
          <Combo value={schema} loading={schemas.loading} options={schemas.items.map((d) => d.name)} onChange={(v) => { setSchema(v); setT(v, tbl); }} placeholder="Select schema" />
        </Field>
      )}
      <Field label="Table or view" required error={tables.error}>
        <Combo value={tbl} loading={tables.loading} options={tables.items.map((d) => ({ value: d.name, hint: d.kind }))} onChange={(v) => setT(schema, v)} placeholder="Select table" />
      </Field>
    </div>
  );
}

// buckets / containers + folder & file browser
export function ObjectPathPicker({ connection, connType, bucket, path, onChange }: {
  connection: string; connType: string; bucket?: string; path: string; onChange: (bucket: string | undefined, path: string, format?: string) => void;
}) {
  const hasBuckets = !["local", "hdfs"].includes(connType);
  const buckets = useDiscover(connection, "buckets", {}, hasBuckets);
  const [conn, setConn] = useState<any>();
  useEffect(() => { api.connection(connection).then(setConn).catch(() => {}); }, [connection]);
  const effBucket = bucket || conn?.values?.bucket || conn?.values?.container || "";
  const [dir, setDir] = useState<string>(() => (path && !path.includes("{{") ? path.slice(0, path.lastIndexOf("/") + 1) : ""));
  const listing = useDiscover(connection, "list", { bucket: effBucket, path: dir }, !hasBuckets || !!effBucket);
  const crumbs = dir.split("/").filter(Boolean);
  const fmtOf = (n: string) => { const m = n.toLowerCase().match(/\.(csv|parquet|json|jsonl|orc|avro|txt)(\.gz)?$/); return m ? (m[1] === "jsonl" ? "json" : m[1] === "txt" ? "csv" : m[1]) : undefined; };
  return (
    <div className="stack">
      {hasBuckets && (
        <Field label={connType === "azure" ? "Container" : "Bucket"} error={buckets.error} help={!bucket && effBucket ? `Default from connection: ${effBucket}` : undefined}>
          <Combo value={bucket || ""} loading={buckets.loading} options={buckets.items.map((b) => b.name)} onChange={(v) => { setDir(""); onChange(v || undefined, path); }} placeholder={effBucket || "Select bucket"} />
        </Field>
      )}
      <div className="browser">
        <div className="path">
          <button type="button" onClick={() => setDir("")}>{hasBuckets ? effBucket || "/" : "/"}</button>
          {crumbs.map((c, i) => <React.Fragment key={i}><span className="muted">/</span><button type="button" onClick={() => setDir(crumbs.slice(0, i + 1).join("/") + "/")}>{c}</button></React.Fragment>)}
          <span className="spacer" />{listing.loading && <Spinner />}
        </div>
        <div className="list">
          {listing.error && <div className="entry muted">{listing.error}</div>}
          {!listing.loading && !listing.error && !listing.items.length && <div className="entry muted">Empty folder</div>}
          {listing.items.map((it) => (
            <div key={it.path} className={`entry ${it.path === path ? "sel" : ""}`}
              onClick={() => it.kind === "folder" ? setDir(it.path) : onChange(bucket, it.path, fmtOf(it.name))}
              onDoubleClick={() => it.kind === "folder" && onChange(bucket, it.path, undefined)}>
              <span>{it.kind === "folder" ? "▸ " : ""}{it.name}</span>
              <span className="muted small">{it.kind === "file" ? `${fmtNum(Math.ceil((it.size || 0) / 1024))} KB` : "folder"}</span>
            </div>
          ))}
        </div>
      </div>
      <Field label="Path" required help="Pick a file above, or type a path. Folders, wildcards (*) and variables like {{ file_tag }} are allowed.">
        <input className="code" value={path} onChange={(e) => onChange(bucket, e.target.value)} placeholder="landing/cbs_{{ file_tag }}.csv" />
      </Field>
      {dir && <button type="button" className="linkbtn small" onClick={() => onChange(bucket, dir)}>Use the whole folder {dir} (Spark output / partitioned data)</button>}
    </div>
  );
}

export function ColumnsPreview({ connection, refObj, onClose }: { connection: string; refObj: any; onClose: () => void }) {
  const [res, setRes] = useState<any>();
  const [err, setErr] = useState<string>();
  useEffect(() => { api.discover(connection, "preview", refObj, 20).then(setRes).catch((e) => setErr(errText(e))); }, []); // eslint-disable-line
  return (
    <Modal title="Data preview (first 20 rows)" onClose={onClose} wide>
      {err && <div className="notice bad">{err}</div>}
      {!res && !err && <Spinner />}
      {res && (
        <div className="tablewrap">
          {res.resolved_file && <p className="muted small">File: {res.resolved_file}</p>}
          <table className="t"><thead><tr>{res.columns.map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
            <tbody>{res.rows.map((r: any[], i: number) => <tr key={i}>{r.map((v, j) => <td key={j}>{v === null ? <span className="muted">null</span> : String(v)}</td>)}</tr>)}</tbody></table>
        </div>
      )}
    </Modal>
  );
}
