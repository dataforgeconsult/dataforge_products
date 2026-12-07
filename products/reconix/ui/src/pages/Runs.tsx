import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../lib/api";
import { Page } from "../components/Page";
import { BalanceBar, Empty, Field, Loading, Markdown, Modal, Pill, Spinner, StageStrip, ago, errText, fmtDur, fmtNum, fmtPct, fmtTime, useAsync, useToast } from "../components/ui";
import { AlertTable } from "./Recons";

const STATUSES = ["", "QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "CANCEL_REQUESTED"];

export function RunList() {
  const nav = useNavigate();
  const [sp, setSp] = useSearchParams();
  const status = sp.get("status") || "";
  const recon = sp.get("recon") || "";
  const runs = useAsync(() => api.runs({ status: status || undefined, recon_id: recon || undefined, limit: 200 }), [status, recon], { poll: 8000 });
  const recons = useAsync(() => api.recons(), []);
  return (
    <Page title="Runs">
      <div className="panel">
        <div className="row" style={{ marginBottom: 12 }}>
          <select style={{ maxWidth: 200 }} value={status} onChange={(e) => setSp({ status: e.target.value, recon })} aria-label="Status">{STATUSES.map((s) => <option key={s} value={s}>{s ? s.toLowerCase().replace("_", " ") : "All statuses"}</option>)}</select>
          <select style={{ maxWidth: 280 }} value={recon} onChange={(e) => setSp({ status, recon: e.target.value })} aria-label="Reconciliation"><option value="">All reconciliations</option>{(recons.data || []).map((r: any) => <option key={r.recon_id} value={r.recon_id}>{r.name}</option>)}</select>
        </div>
        <Loading loading={runs.loading && !runs.data} error={runs.error}>
          {(runs.data || []).length === 0 ? <Empty title="No runs match these filters" /> : (
            <div className="tablewrap"><table className="t">
              <thead><tr><th>Reconciliation</th><th>Business date</th><th>Status</th><th>Stage</th><th>Triggered by</th><th className="num">Exceptions</th><th className="num">Took</th><th>Started</th></tr></thead>
              <tbody>{(runs.data || []).map((r: any) => (
                <tr key={r.run_id} className="click" onClick={() => nav(`/runs/${r.run_id}`)}>
                  <td><b>{r.recon_id}</b><div className="muted small">{r.run_id.slice(-26)} · attempt {r.attempt}</div></td>
                  <td>{r.business_date || "–"}</td><td><Pill status={r.status} /></td><td className="small">{r.current_stage || "–"}</td>
                  <td className="small">{r.triggered_by || "–"}</td><td className="num">{fmtNum(r.summary?.totals?.exceptions)}</td>
                  <td className="num">{fmtDur(r.duration_seconds)}</td><td className="small">{ago(r.created_at)}</td>
                </tr>))}</tbody></table></div>)}
        </Loading>
      </div>
    </Page>
  );
}

export function RunDetail() {
  const { rid } = useParams();
  const toast = useToast();
  const run = useAsync(() => api.run(rid!), [rid]);
  const [events, setEvents] = useState<any[]>([]);
  const [live, setLive] = useState<Record<string, string>>({});
  const [resumeOpen, setResumeOpen] = useState(false);
  const [report, setReport] = useState<any>();
  const [reportBusy, setReportBusy] = useState(false);
  const r = run.data;
  const active = r && ["QUEUED", "RUNNING", "CANCEL_REQUESTED"].includes(r.status);

  // live updates: server-sent events while the run is active
  useEffect(() => {
    api.runEvents(rid!).then(setEvents).catch(() => {});
    api.runReport(rid!).then(setReport).catch(() => {});
  }, [rid]);
  useEffect(() => {
    if (!active) return;
    const es = new EventSource(api.eventStreamUrl(rid!));
    const onAny = (e: MessageEvent) => {
      try {
        const ev = JSON.parse(e.data);
        if (!ev.event_type) return;
        setEvents((x) => (x.some((y) => y.id === ev.id) ? x : [...x, ev]));
        if (ev.stage) setLive((m) => ({ ...m, [ev.stage]: ev.status === "RESTORED" ? "COMPLETED" : ev.status }));
        if (["STAGE_COMPLETED", "STAGE_FAILED", "RUN_COMPLETED", "RUN_FAILED", "RUN_CANCELLED", "LEG_METRICS"].includes(ev.event_type)) run.reload(true);
      } catch { /* ignore */ }
    };
    ["RUN_STARTED", "RUN_RESUMED", "STAGE_STARTED", "STAGE_COMPLETED", "STAGE_SKIPPED", "STAGE_FAILED", "LEG_METRICS", "ALERT_RAISED", "RUN_COMPLETED", "RUN_FAILED", "RUN_CANCELLED", "NOTIFICATION_SENT", "AI_REPORT_READY"].forEach((t) => es.addEventListener(t, onAny as any));
    es.addEventListener("END", () => { es.close(); run.reload(true); });
    es.onerror = () => { /* browser reconnects automatically */ };
    const poll = setInterval(() => run.reload(true), 10000);
    return () => { es.close(); clearInterval(poll); };
  }, [rid, active]); // eslint-disable-line

  const cancel = async () => { if (!confirm("Cancel this run? You can resume it later.")) return; try { await api.cancel(rid!); toast("Cancel requested"); run.reload(true); } catch (e) { toast(errText(e), true); } };
  const genReport = async () => { setReportBusy(true); try { setReport(await api.createRunReport(rid!)); } catch (e) { toast(errText(e), true); } finally { setReportBusy(false); } };
  const s = r?.summary || {};
  const legs = Object.entries(s.legs || {}) as [string, any][];
  return (
    <Page title={r ? `${r.recon_id}` : "Run"} crumbs={[{ to: "/runs", label: "Runs" }, { label: rid!.slice(-26) }]}
      actions={r && <>
        <Link className="btn" to={`/recons/${r.recon_id}`}>Reconciliation</Link>
        {active && <button className="btn danger" onClick={cancel} disabled={r.status === "CANCEL_REQUESTED"}>Cancel run</button>}
        {["FAILED", "CANCELLED", "COMPLETED"].includes(r.status) && <button className="btn primary" onClick={() => setResumeOpen(true)}>{r.status === "COMPLETED" ? "Re-run from a stage" : "Resume"}</button>}
      </>}>
      <Loading loading={run.loading && !r} error={run.error}>{r && <>
        <div className="panel">
          <div className="grid4">
            <div><div className="muted small">Status</div><Pill status={r.status} /></div>
            <div><div className="muted small">Business date</div><b>{r.business_date || "–"}</b></div>
            <div><div className="muted small">Duration</div><b>{fmtDur(r.duration_seconds ?? s.duration_seconds)}</b> <span className="muted small">attempt {r.attempt}</span></div>
            <div><div className="muted small">Triggered by</div>{r.triggered_by || "–"}<div className="muted small">{fmtTime(r.created_at)}</div></div>
          </div>
          {r.error && <div className="notice bad" style={{ marginTop: 12 }}><b>{r.status === "CANCELLED" ? "Cancelled" : "Failed"} at {s.failed_stage || r.current_stage || "start"}.</b> {r.error.slice(0, 600)}<div className="small" style={{ marginTop: 4 }}>Fix the cause, then resume: completed stages are restored from checkpoints.</div></div>}
          <h3 style={{ marginTop: 16 }}>Stages</h3>
          <StageStrip stages={r.stages || []} live={live} />
          <div className="muted small" style={{ marginTop: 6 }}>{r.worker ? `Worker ${r.worker}` : ""}{r.spark_app_id ? ` · Spark app ${r.spark_app_id}` : ""}</div>
        </div>

        {legs.map(([name, m]) => (
          <div className="panel" key={name}>
            <div className="panel-head"><h2>{name}</h2><span className="muted small">{m.direction} · {fmtNum(m.exceptions)} exceptions · {fmtPct(m.exception_rate)} exception rate</span></div>
            <BalanceBar m={m} />
            <div className="grid3" style={{ marginTop: 14 }}>
              <div><div className="muted small">Matched by rule</div>{Object.entries(m.matched_by_rule || {}).map(([k, v]: any) => <div key={k} className="small">{k}: <b>{fmtNum(v.MATCHED || 0)}</b> matched{v.MISMATCHED ? `, ${fmtNum(v.MISMATCHED)} mismatched` : ""}</div>)}</div>
              <div><div className="muted small">Fields that differed</div>{Object.entries(m.top_mismatch_fields || {}).map(([k, v]: any) => <div key={k} className="small">{k}: <b>{fmtNum(v)}</b></div>)}{!Object.keys(m.top_mismatch_fields || {}).length && <span className="small muted">none</span>}</div>
              <div><div className="muted small">Amounts (left / right)</div>{Object.values(m.amounts || {}).some((v: any) => v.left !== null || v.right !== null) ?
                Object.entries(m.amounts || {}).map(([k, v]: any) => <div key={k} className="small">{k.toLowerCase().replace(/_/g, " ")}: {v.left !== null ? Number(v.left).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "–"} / {v.right !== null ? Number(v.right).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "–"}</div>)
                : <span className="small muted">Set amount columns on the leg to see values</span>}</div>
            </div>
          </div>
        ))}

        {Object.entries(s.consolidated || {}).map(([name, m]: [string, any]) => (
          <div className="panel" key={`c-${name}`}>
            <div className="panel-head"><h2>{name}: all sources</h2><span className="muted small">{fmtNum(m.anchor_records)} left records · {fmtPct(m.all_matched_rate)} matched in every required source</span></div>
            <div className="grid4">
              {[["Matched everywhere", m.all_matched], ["Partly matched", m.partial], ["Field differences", m.mismatched], ["Not found", m.unmatched]].map(([k, v]: any) =>
                <div key={k}><div className="muted small">{k}</div><b>{fmtNum(v)}</b></div>)}
            </div>
            <table className="t" style={{ marginTop: 12 }}>
              <thead><tr><th>Source</th><th className="num">Matched</th><th className="num">Mismatched</th><th className="num">Missing</th><th className="num">Duplicate</th><th className="num">Not expected</th></tr></thead>
              <tbody>{(m.sources || []).map((src: string) => { const b = m.by_source?.[src] || {}; return (
                <tr key={src}><td>{src}</td><td className="num">{fmtNum(b.MATCHED || 0)}</td><td className="num">{fmtNum(b.MISMATCHED || 0)}</td><td className="num">{fmtNum(b.FORWARD_UNMATCHED || 0)}</td><td className="num">{fmtNum(b.DUPLICATE_LEFT || 0)}</td><td className="num">{fmtNum(b.NOT_APPLICABLE || 0)}</td></tr>); })}</tbody>
            </table>
          </div>
        ))}

        {Object.keys(s.datasets || {}).length > 0 && (
          <div className="panel"><h2>Sources read</h2>
            <table className="t"><thead><tr><th>Source</th><th className="num">Rows</th><th className="num">Time</th></tr></thead>
              <tbody>{Object.entries(s.datasets).map(([k, v]: any) => <tr key={k}><td>{k}</td><td className="num">{fmtNum(v.rows)}</td><td className="num">{fmtDur(v.duration_seconds)}</td></tr>)}</tbody></table></div>
        )}

        <div className="grid2" style={{ marginTop: 16, alignItems: "start" }}>
          <div className="panel">
            <div className="panel-head"><h2>AI run report</h2><button className="btn sm" onClick={genReport} disabled={reportBusy || active}>{reportBusy && <Spinner />}{report ? "Regenerate" : "Generate"}</button></div>
            {report ? <><Markdown text={report.content} /><p className="muted small">Model {report.model} · {fmtTime(report.created_at)}</p></> : <p className="muted">No report yet.</p>}
          </div>
          <div className="stack">
            <RunAlerts rid={rid!} />
            <div className="panel"><h2>Event log</h2>
              <div style={{ maxHeight: 360, overflowY: "auto" }}><table className="t small"><tbody>
                {[...events].reverse().map((e) => <tr key={e.id || e.event_id}><td className="muted" style={{ whiteSpace: "nowrap" }}>{new Date((e.created_at || e.ts || "").replace(/Z?$/, "Z")).toLocaleTimeString()}</td><td>{e.event_type.toLowerCase().replace(/_/g, " ")}</td><td>{e.stage || ""}</td></tr>)}
              </tbody></table></div></div>
          </div>
        </div>
        {resumeOpen && <ResumeModal run={r} onClose={() => setResumeOpen(false)} onDone={() => { setResumeOpen(false); setLive({}); run.reload(); }} />}
      </>}</Loading>
    </Page>
  );
}

function RunAlerts({ rid }: { rid: string }) {
  const toast = useToast();
  const al = useAsync(() => api.runAlerts(rid), [rid]);
  if (!al.data?.length) return null;
  return <div className="panel"><h2>Alerts</h2><AlertTable alerts={al.data} onAck={async (id) => { await api.ackAlert(id); toast("Alert acknowledged"); al.reload(true); }} /></div>;
}

function ResumeModal({ run, onClose, onDone }: any) {
  const toast = useToast();
  const [from, setFrom] = useState("");
  const go = async () => {
    try { await api.resume(run.run_id, from || undefined); toast(from ? `Re-running from ${from}` : "Resuming from the last completed stage"); onDone(); }
    catch (e) { toast(errText(e), true); }
  };
  return (
    <Modal title="Resume run" onClose={onClose} footer={<><button className="btn ghost" onClick={onClose}>Cancel</button><button className="btn primary" onClick={go}>Resume</button></>}>
      <p>The run keeps its ID and its frozen dates and variables. Completed sources and legs are restored from checkpoints instead of being read again.</p>
      <Field label="Start from" help="Leave as automatic to continue after the last completed stage">
        <select value={from} onChange={(e) => setFrom(e.target.value)}><option value="">Automatic</option>{(run.stages || []).map((s: any) => <option key={s.name} value={s.name}>{s.name} ({s.status.toLowerCase()})</option>)}</select>
      </Field>
    </Modal>
  );
}
