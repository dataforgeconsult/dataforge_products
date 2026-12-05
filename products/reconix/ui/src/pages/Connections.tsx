import React, { useState } from "react";
import { api } from "../lib/api";
import { Page } from "../components/Page";
import { ConnectionForm, ObjectPathPicker, SqlTablePicker, typeInfo, useCatalog, useDiscover, ColumnsPreview } from "../components/connections";
import { Empty, Loading, Modal, Pill, Spinner, ago, errText, useAsync, useToast } from "../components/ui";

export default function Connections() {
  const toast = useToast();
  const cat = useCatalog();
  const list = useAsync(() => api.connections(), []);
  const [edit, setEdit] = useState<any>(null);
  const [browse, setBrowse] = useState<any>(null);
  const [testing, setTesting] = useState<string>("");
  const [group, setGroup] = useState("");
  const test = async (name: string) => {
    setTesting(name);
    try { const r = await api.testSaved(name); toast(r.ok ? `${name}: ${r.message}` : `${name}: ${r.message}`, !r.ok); list.reload(true); }
    catch (e) { toast(errText(e), true); } finally { setTesting(""); }
  };
  const remove = async (name: string) => {
    if (!confirm(`Delete connection ${name}? Recons that use it will fail until it is recreated.`)) return;
    try { await api.deleteConnection(name); toast("Connection deleted"); list.reload(true); } catch (e) { toast(errText(e), true); }
  };
  const groups = Array.from(new Set((cat?.connection_types || []).map((t: any) => t.group))) as string[];
  const shown = (list.data || []).filter((c: any) => !group || typeInfo(cat, c.type)?.group === group);
  return (
    <Page title="Connections" actions={<button className="btn primary" onClick={() => setEdit({})}>New connection</button>}>
      <div className="panel">
        <p className="muted">Databases, object storage (S3, StorageGRID, MinIO, Azure, GCS, HDFS), Kafka, MongoDB and REST APIs. Passwords and keys are encrypted and never shown again; recons refer to connections by name.</p>
        <div className="row" style={{ margin: "8px 0 12px" }}>
          <span className={`chip click ${!group ? "on" : ""}`} onClick={() => setGroup("")}>All</span>
          {groups.map((g) => <span key={g} className={`chip click ${group === g ? "on" : ""}`} onClick={() => setGroup(g)}>{g}</span>)}
        </div>
        <Loading loading={list.loading} error={list.error}>
          {shown.length === 0 ? <Empty title="No connections yet" action={<button className="btn primary" onClick={() => setEdit({})}>New connection</button>}>Add the databases and storage your reconciliations read from and write to.</Empty> : (
            <div className="tablewrap"><table className="t">
              <thead><tr><th>Name</th><th>Type</th><th>Where</th><th>Last test</th><th /></tr></thead>
              <tbody>{shown.map((c: any) => (
                <tr key={c.name}>
                  <td><b>{c.name}</b>{c.description && <div className="muted small">{c.description}</div>}</td>
                  <td>{c.type_label}</td>
                  <td className="small">{c.values.host ? `${c.values.host}:${c.values.port ?? ""}${c.values.database ? "/" + c.values.database : ""}` : c.values.endpoint || c.values.account_name || c.values.bucket || c.values.base_path || c.values.bootstrap_servers || c.values.base_url || c.values.namenode || c.values.path || "–"}</td>
                  <td>{c.last_test_ok === null || c.last_test_ok === undefined ? <span className="muted small">never</span> : <><Pill status={c.last_test_ok ? "ok" : "failed"} /><div className="muted small" title={c.last_test_message}>{ago(c.last_test_at)}</div></>}</td>
                  <td className="num"><div className="row end">
                    <button className="btn sm" onClick={() => test(c.name)} disabled={testing === c.name}>{testing === c.name && <Spinner />}Test</button>
                    {(typeInfo(cat, c.type)?.actions || []).length > 1 && <button className="btn sm" onClick={() => setBrowse(c)}>Browse</button>}
                    <button className="btn sm" onClick={() => setEdit(c)}>Edit</button>
                    <button className="btn sm danger" onClick={() => remove(c.name)}>Delete</button>
                  </div></td>
                </tr>))}</tbody></table></div>)}
        </Loading>
      </div>
      {edit && <Modal title={edit.name ? `Edit ${edit.name}` : "New connection"} onClose={() => setEdit(null)} wide>
        <ConnectionForm initial={edit.name ? edit : undefined} onCancel={() => setEdit(null)} onSaved={() => { setEdit(null); list.reload(true); }} />
      </Modal>}
      {browse && <BrowseModal conn={browse} onClose={() => setBrowse(null)} />}
    </Page>
  );
}

function BrowseModal({ conn, onClose }: any) {
  const cat = useCatalog();
  const kind = typeInfo(cat, conn.type)?.kind;
  const [table, setTable] = useState<string>("");
  const [database, setDatabase] = useState<string>();
  const [obj, setObj] = useState<{ bucket?: string; path: string; format?: string }>({ path: "" });
  const [preview, setPreview] = useState<any>();
  const ref = kind === "jdbc" ? { table: table.split(".").pop(), schema: table.includes(".") ? table.split(".").slice(0, -1).join(".") : undefined, database }
    : kind === "object" ? { bucket: obj.bucket, path: obj.path, format: obj.format } : { topic: table, collection: table, database };
  const cols = useDiscover(conn.name, "columns", ref, (kind === "jdbc" && !!table) || (kind === "object" && !!obj.path && !obj.path.endsWith("/")));
  const topics = useDiscover(kind === "kafka" ? conn.name : undefined, "topics", {});
  return (
    <Modal title={`Browse ${conn.name}`} onClose={onClose} wide>
      <div className="stack">
        {kind === "jdbc" && <SqlTablePicker connection={conn.name} connType={conn.type} database={database} table={table} onChange={(d, t) => { setDatabase(d); setTable(t); }} />}
        {kind === "object" && <ObjectPathPicker connection={conn.name} connType={conn.type} bucket={obj.bucket} path={obj.path} onChange={(bucket, path, format) => setObj({ bucket, path, format })} />}
        {kind === "kafka" && <div className="chips">{topics.loading ? <Spinner /> : topics.items.map((t: any) => <span key={t.name} className={`chip click ${table === t.name ? "on" : ""}`} onClick={() => setTable(t.name)}>{t.name}</span>)}</div>}
        {(cols.items.length > 0 || cols.loading || cols.error) && <div>
          <div className="row"><h3 style={{ margin: 0 }}>Columns</h3>{cols.loading && <Spinner />}<span className="spacer" />
            {kind !== "kafka" && <button className="btn sm" onClick={() => setPreview(ref)}>Preview data</button>}</div>
          {cols.error && <div className="notice bad">{cols.error}</div>}
          <table className="t small" style={{ marginTop: 8 }}><tbody>{cols.items.map((c: any) => <tr key={c.name}><td>{c.name}</td><td className="muted">{c.type}</td></tr>)}</tbody></table>
        </div>}
      </div>
      {preview && <ColumnsPreview connection={conn.name} refObj={preview} onClose={() => setPreview(undefined)} />}
    </Modal>
  );
}
