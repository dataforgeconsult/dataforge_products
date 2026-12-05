import React, { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { Page } from "../components/Page";
import { Empty, Field, Loading, Pill, Spinner, errText, fmtPct, fmtTime, useAsync, useToast } from "../components/ui";

export function Drafts() {
  const nav = useNavigate();
  const toast = useToast();
  const drafts = useAsync(() => api.drafts(), []);
  const models = useAsync(() => api.models(), []);
  const [file, setFile] = useState<File | null>(null);
  const [hint, setHint] = useState("");
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const upload = async () => {
    if (!file) return;
    setBusy(true);
    try { const d = await api.createDraft(file, hint, model || undefined); toast("Draft ready for review"); nav(`/ai/drafts/${d.draft_id}`); }
    catch (e) { toast(errText(e), true); } finally { setBusy(false); }
  };
  const modelList: string[] = models.data?.available || models.data?.configured || [];
  return (
    <Page title="AI configuration drafts">
      <div className="panel">
        <h2>Generate a reconciliation from an FRD or PRD</h2>
        <p className="muted">Upload the requirements document. The AI proposes a configuration with its assumptions and open questions; nothing runs until someone reviews and approves it.</p>
        <div className="form-grid">
          <Field label="Document" required help="PDF, Word (.docx), Markdown, text or Excel mapping sheet"><input type="file" accept=".pdf,.docx,.md,.txt,.xlsx" onChange={(e) => setFile(e.target.files?.[0] || null)} /></Field>
          <Field label="Model"><select value={model} onChange={(e) => setModel(e.target.value)}><option value="">Default</option>{modelList.map((m) => <option key={m}>{m}</option>)}</select></Field>
          <Field label="Guidance for the AI (optional)" className="wide"><input value={hint} onChange={(e) => setHint(e.target.value)} placeholder="Switch is Oracle, CBS is SQL Server; exceptions go to RECON.EXCEPTIONS" /></Field>
        </div>
        <button className="btn primary" style={{ marginTop: 12 }} onClick={upload} disabled={!file || busy}>{busy && <Spinner />}{busy ? "Reading document…" : "Generate draft"}</button>
      </div>
      <div className="panel">
        <h2>Drafts</h2>
        <Loading loading={drafts.loading} error={drafts.error}>
          {(drafts.data || []).length === 0 ? <Empty title="No drafts yet" /> : (
            <table className="t"><thead><tr><th>Document</th><th>Recon ID</th><th>Status</th><th className="num">Confidence</th><th>Created</th></tr></thead>
              <tbody>{(drafts.data || []).map((d: any) => <tr key={d.draft_id} className="click" onClick={() => nav(`/ai/drafts/${d.draft_id}`)}>
                <td>{d.source_filename}</td><td>{d.recon_id || "–"}</td><td><Pill status={d.status} /></td><td className="num">{d.confidence !== null ? fmtPct(d.confidence, 0) : "–"}</td><td className="small">{fmtTime(d.created_at)}</td></tr>)}</tbody></table>)}
        </Loading>
      </div>
    </Page>
  );
}

export function DraftDetail() {
  const { id } = useParams();
  const nav = useNavigate();
  const toast = useToast();
  const d = useAsync(() => api.draft(id!), [id]);
  const [yamlText, setYaml] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState("");
  const x = d.data;
  const text = yamlText ?? x?.config_yaml ?? "";
  const pending = x?.status === "PENDING_REVIEW" || x?.status === "FAILED";
  const run = async (what: string, fn: () => Promise<any>, msg: string) => {
    setBusy(what);
    try { const r = await fn(); toast(msg); return r; } catch (e) { toast(errText(e), true); } finally { setBusy(""); }
  };
  return (
    <Page title={x?.source_filename || "Draft"} crumbs={[{ to: "/ai/drafts", label: "AI drafts" }, { label: id! }]}
      actions={x && pending && <>
        <button className="btn" onClick={() => nav("/recons/new", { state: { yaml: text } })}>Open in form</button>
        <button className="btn danger" disabled={!!busy} onClick={() => run("reject", () => api.rejectDraft(id!, comment), "Draft rejected").then(() => d.reload(true))}>Reject</button>
        <button className="btn primary" disabled={!!busy} onClick={async () => { const r = await run("approve", () => api.approveDraft(id!, comment), "Approved — reconciliation created"); if (r) nav(`/recons/${r.recon_id}`); }}>{busy === "approve" && <Spinner />}Approve and create</button>
      </>}>
      <Loading loading={d.loading} error={d.error}>{x && <div className="grid2" style={{ alignItems: "start" }}>
        <div className="stack">
          <div className="panel">
            <div className="row"><Pill status={x.status} /><span className="muted small">Model {x.model} · confidence {x.confidence !== null ? fmtPct(x.confidence, 0) : "–"} · {fmtTime(x.created_at)}</span></div>
            {x.validation_errors?.length > 0 && <div className="notice bad" style={{ marginTop: 12 }}>{x.validation_errors.map((e: string, i: number) => <div key={i}>{e}</div>)}</div>}
          </div>
          <div className="panel"><h2>Open questions for the reviewer</h2>{x.open_questions?.length ? <ul>{x.open_questions.map((q: string, i: number) => <li key={i}>{q}</li>)}</ul> : <p className="muted">None.</p>}</div>
          <div className="panel"><h2>Assumptions the AI made</h2>{x.assumptions?.length ? <ul>{x.assumptions.map((q: string, i: number) => <li key={i}>{q}</li>)}</ul> : <p className="muted">None.</p>}</div>
          {x.field_sources?.length > 0 && <div className="panel"><h2>Where each setting came from</h2><table className="t small"><tbody>{x.field_sources.map((f: any, i: number) => <tr key={i}><td><code>{f.field}</code></td><td>{f.source}</td></tr>)}</tbody></table></div>}
          {pending && <div className="panel"><Field label="Review comment"><input value={comment} onChange={(e) => setComment(e.target.value)} /></Field></div>}
        </div>
        <div className="panel">
          <div className="panel-head"><h2>Proposed configuration</h2>
            {pending && <button className="btn sm" disabled={yamlText === null || !!busy} onClick={() => run("save", () => api.editDraft(id!, text), "Edits saved and re-checked").then(() => { setYaml(null); d.reload(true); })}>{busy === "save" && <Spinner />}Save edits</button>}</div>
          <textarea className="code" style={{ minHeight: 560 }} value={text} readOnly={!pending} onChange={(e) => setYaml(e.target.value)} spellCheck={false} />
        </div>
      </div>}</Loading>
    </Page>
  );
}
