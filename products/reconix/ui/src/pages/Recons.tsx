import React, { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../lib/api";
import { Page } from "../components/Page";
import { BalanceBar, Empty, Field, Loading, Markdown, Modal, Pill, Spark, Spinner, Tabs, ago, errText, fmtDur, fmtNum, fmtPct, fmtTime, useAsync, useToast } from "../components/ui";
import { firstLeg } from "./Dashboard";
import { ScheduleList } from "./Schedules";

export function ReconList() {
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const recons = useAsync(() => api.recons(), []);
  const runs = useAsync(() => api.runs({ limit: 300 }), []);
  const last = (id: string) => (runs.data || []).find((r: any) => r.recon_id === id);
  const list = (recons.data || []).filter((r: any) => !q || `${r.recon_id} ${r.name} ${(r.tags || []).join(" ")}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <Page title="Reconciliations" actions={<><Link className="btn" to="/ai/drafts">Generate from FRD</Link><Link className="btn primary" to="/recons/new">Onboard reconciliation</Link></>}>
      <div className="panel">
        <div className="row" style={{ marginBottom: 12 }}><input style={{ maxWidth: 320 }} placeholder="Search by name, ID or tag" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <Loading loading={recons.loading} error={recons.error}>
          {list.length === 0 ? <Empty title="No reconciliations yet" action={<Link className="btn primary" to="/recons/new">Onboard reconciliation</Link>}>Set up sources, matching legs and notifications in a guided form.</Empty> : (
            <div className="tablewrap"><table className="t">
              <thead><tr><th>Reconciliation</th><th>Owner</th><th>Version</th><th>Last run</th><th>First leg</th><th className="num">Match</th><th>Status</th></tr></thead>
              <tbody>{list.map((r: any) => {
                const lr = last(r.recon_id); const l = firstLeg(lr);
                return (
                  <tr key={r.recon_id} className="click" onClick={() => nav(`/recons/${r.recon_id}`)}>
                    <td><b>{r.name}</b><div className="muted small">{r.recon_id}{r.tags?.length ? ` · ${r.tags.join(", ")}` : ""}</div></td>
                    <td className="small">{r.owner || "–"}</td><td>v{r.current_version}</td>
                    <td>{lr ? <><Pill status={lr.status} /><div className="muted small">{ago(lr.created_at)}</div></> : <span className="muted">never</span>}</td>
                    <td>{l ? <BalanceBar m={l} compact /> : "–"}</td><td className="num">{l ? fmtPct(l.match_rate_forward, 1) : "–"}</td>
                    <td>{r.active ? <Pill status="active" /> : <Pill status="disabled" />}</td>
                  </tr>
                );
              })}</tbody></table></div>
          )}
        </Loading>
      </div>
    </Page>
  );
}

export function RunNowModal({ recon, params, onClose }: { recon: string; params: Record<string, any>; onClose: () => void }) {
  const nav = useNavigate();
  const toast = useToast();
  const [p, setP] = useState<Record<string, string>>(Object.fromEntries(Object.keys(params).map((k) => [k, ""])));
  const [extra, setExtra] = useState("");
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    try {
      const body = Object.fromEntries(Object.entries(p).filter(([, v]) => v !== ""));
      extra.split("\n").forEach((l) => { const [k, ...v] = l.split("="); if (k.trim() && v.length) body[k.trim()] = v.join("=").trim(); });
      const r = await api.trigger(recon, body);
      toast("Run queued");
      nav(`/runs/${r.run_id}`);
    } catch (e) { toast(errText(e), true); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Run ${recon}`} onClose={onClose} footer={<><button className="btn ghost" onClick={onClose}>Cancel</button><button className="btn primary" onClick={go} disabled={busy}>{busy && <Spinner />}Run now</button></>}>
      <p className="muted">Leave a value empty to use the default shown.</p>
      <div className="form-grid">{Object.keys(p).map((k) => <Field key={k} label={k}><input value={p[k]} placeholder={String(params[k])} onChange={(e) => setP({ ...p, [k]: e.target.value })} /></Field>)}</div>
      <Field label="Other parameters" help="key=value, one per line"><textarea className="code" value={extra} onChange={(e) => setExtra(e.target.value)} /></Field>
    </Modal>
  );
}

export function ReconDetail() {
  const { id } = useParams();
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") || "runs";
  const toast = useToast();
  const recon = useAsync(() => api.recon(id!), [id]);
  const [runOpen, setRunOpen] = useState(false);
  const r = recon.data;
  const toggle = async () => {
    try { r.active ? await api.disableRecon(id!) : await api.enableRecon(id!); toast(r.active ? "Disabled: runs and schedules will not start" : "Enabled"); recon.reload(true); }
    catch (e) { toast(errText(e), true); }
  };
  return (
    <Page title={r?.name || id} crumbs={[{ to: "/recons", label: "Reconciliations" }, { label: id! }]}
      actions={r && <>
        <button className="btn" onClick={toggle}>{r.active ? "Disable" : "Enable"}</button>
        <Link className="btn" to={`/recons/${id}/edit`}>Edit</Link>
        <button className="btn primary" onClick={() => setRunOpen(true)} disabled={!r.active}>Run now</button></>}>
      <Loading loading={recon.loading} error={recon.error}>
        {r && <>
          <div className="panel">
            <div className="grid4">
              <div><div className="muted small">Recon ID</div><b>{r.recon_id}</b></div>
              <div><div className="muted small">Version</div><b>v{r.version}</b> <span className="muted small">updated {ago(r.updated_at)}</span></div>
              <div><div className="muted small">Owner</div>{r.owner || "–"}</div>
              <div><div className="muted small">Status</div>{r.active ? <Pill status="active" /> : <Pill status="disabled" />}</div>
            </div>
            {r.description && <p style={{ marginTop: 12 }}>{r.description}</p>}
            <div className="row small muted" style={{ marginTop: 8 }}>
              {(r.config.datasets || []).map((d: any) => <span className="chip" key={d.name}>{d.name} · {d.connector}{d.connection ? ` · ${d.connection}` : ""}</span>)}
              {(r.config.legs || []).map((l: any) => <span className="chip on" key={l.name}>{l.name}: {l.left} ⇄ {l.right}</span>)}
            </div>
          </div>
          <div style={{ marginTop: 16 }}>
            <Tabs value={tab} onChange={(t) => setSp({ tab: t })} tabs={[{ id: "runs", label: "Runs" }, { id: "schedules", label: "Schedules" }, { id: "insights", label: "Insights" }, { id: "alerts", label: "Alerts" }, { id: "versions", label: "Versions" }, { id: "yaml", label: "Configuration" }]} />
            {tab === "runs" && <ReconRuns id={id!} />}
            {tab === "schedules" && <ScheduleList reconId={id!} params={r.config.parameters || {}} />}
            {tab === "insights" && <Insights id={id!} />}
            {tab === "alerts" && <ReconAlerts id={id!} />}
            {tab === "versions" && <Versions id={id!} />}
            {tab === "yaml" && <YamlView id={id!} />}
          </div>
          {runOpen && <RunNowModal recon={id!} params={r.config.parameters || {}} onClose={() => setRunOpen(false)} />}
        </>}
      </Loading>
    </Page>
  );
}

function ReconRuns({ id }: { id: string }) {
  const nav = useNavigate();
  const runs = useAsync(() => api.runs({ recon_id: id, limit: 100 }), [id], { poll: 8000 });
  return (
    <div className="panel"><Loading loading={runs.loading && !runs.data} error={runs.error}>
      {(runs.data || []).length === 0 ? <Empty title="No runs yet">Use Run now, or add a schedule.</Empty> : (
        <div className="tablewrap"><table className="t">
          <thead><tr><th>Started</th><th>Business date</th><th>Status</th><th>Triggered by</th><th>Legs</th><th className="num">Exceptions</th><th className="num">Took</th></tr></thead>
          <tbody>{(runs.data || []).map((x: any) => {
            const legs = Object.values(x.summary?.legs || {}) as any[];
            return <tr key={x.run_id} className="click" onClick={() => nav(`/runs/${x.run_id}`)}>
              <td>{fmtTime(x.created_at)}<div className="muted small">attempt {x.attempt}</div></td><td>{x.business_date || "–"}</td><td><Pill status={x.status} /></td>
              <td className="small">{x.triggered_by || "–"}</td><td><div className="stack" style={{ gap: 4 }}>{legs.map((l, i) => <BalanceBar key={i} m={l} compact />)}</div></td>
              <td className="num">{fmtNum(x.summary?.totals?.exceptions)}</td><td className="num">{fmtDur(x.duration_seconds)}</td></tr>;
          })}</tbody></table></div>)}
    </Loading></div>
  );
}

function Insights({ id }: { id: string }) {
  const [days, setDays] = useState(30);
  const [withAi, setWithAi] = useState(false);
  const ins = useAsync(() => api.insights(id, days, withAi), [id, days, withAi]);
  const s = ins.data?.stats;
  return (
    <div className="stack">
      <div className="panel"><div className="row">
        <Field label="Period"><select value={days} onChange={(e) => setDays(Number(e.target.value))}>{[7, 30, 90, 180].map((d) => <option key={d} value={d}>Last {d} days</option>)}</select></Field>
        <span className="spacer" /><button className="btn" onClick={() => setWithAi(true)} disabled={withAi && ins.loading}>{withAi && ins.loading && <Spinner />}Write AI briefing</button>
      </div></div>
      <Loading loading={ins.loading && !s} error={ins.error}>{s && <>
        <div className="panel"><div className="grid4">
          <div className="figure"><div className="v">{fmtNum(s.total_runs)}</div><div className="l">Runs</div></div>
          <div className={`figure ${s.failure_rate ? "bad" : "ok"}`}><div className="v">{fmtPct(s.failure_rate, 1)}</div><div className="l">Failure rate</div></div>
          <div className="figure"><div className="v">{fmtDur(s.avg_duration_seconds)}</div><div className="l">Average duration (p95 {fmtDur(s.p95_duration_seconds)})</div></div>
          <div className={`figure ${s.unacknowledged_alerts ? "warn" : ""}`}><div className="v">{fmtNum(s.unacknowledged_alerts)}</div><div className="l">Open alerts</div></div>
        </div></div>
        {Object.entries(s.legs).map(([leg, L]: any) => (
          <div className="panel" key={leg}>
            <div className="panel-head"><h2>{leg}</h2><span className="muted small">{L.runs} completed runs</span></div>
            <div className="grid3">
              <div><div className="muted small">Match rate (avg / latest / lowest)</div><b>{fmtPct(L.avg_match_rate)}</b> / {fmtPct(L.latest_match_rate)} / {fmtPct(L.min_match_rate)}
                <div className="small" style={{ color: L.match_rate_trend < 0 ? "var(--fail)" : "var(--match)" }}>{L.match_rate_trend === null ? "" : L.match_rate_trend < 0 ? "Getting worse" : "Stable or improving"}</div></div>
              <div><div className="muted small">Match rate trend</div><Spark values={L.series.map((x: any) => x.match_rate || 0)} /></div>
              <div><div className="muted small">Fields that differ most</div>{Object.entries(L.recurring_mismatch_fields).map(([f, n]: any) => <div key={f} className="small">{f} <b>{fmtNum(n)}</b></div>)}{!Object.keys(L.recurring_mismatch_fields).length && <span className="muted small">none</span>}</div>
            </div>
            {L.anomalies.length > 0 && <div className="notice warn" style={{ marginTop: 12 }}>Unusual exception counts on {L.anomalies.map((a: any) => `${a.business_date} (${fmtNum(a.exceptions)})`).join(", ")}</div>}
          </div>
        ))}
        {ins.data.narrative && <div className="panel"><h2>AI briefing</h2><Markdown text={ins.data.narrative} /><p className="muted small">Model: {ins.data.model}</p></div>}
        {ins.data.error && <div className="notice warn">AI briefing unavailable: {ins.data.error}</div>}
      </>}</Loading>
    </div>
  );
}

export function AlertTable({ alerts, onAck }: { alerts: any[]; onAck: (id: number) => void }) {
  return alerts.length === 0 ? <Empty title="No alerts">Alerts appear when a run breaks a threshold or looks unusual.</Empty> : (
    <table className="t"><thead><tr><th>Severity</th><th>Alert</th><th>Recon / run</th><th>Raised</th><th /></tr></thead>
      <tbody>{alerts.map((a) => <tr key={a.id}><td><Pill status={a.severity} /></td><td>{a.message}</td>
        <td className="small"><Link to={`/recons/${a.recon_id}`}>{a.recon_id}</Link>{a.run_id && <div><Link to={`/runs/${a.run_id}`}>{a.run_id.slice(-17)}</Link></div>}</td>
        <td className="small">{fmtTime(a.created_at)}</td>
        <td className="num">{a.acknowledged ? <span className="muted small">Acknowledged</span> : <button className="btn sm" onClick={() => onAck(a.id)}>Acknowledge</button>}</td></tr>)}</tbody></table>);
}

function ReconAlerts({ id }: { id: string }) {
  const toast = useToast();
  const al = useAsync(() => api.reconAlerts(id), [id]);
  return <div className="panel"><Loading loading={al.loading} error={al.error}><AlertTable alerts={al.data || []} onAck={async (aid) => { await api.ackAlert(aid); toast("Alert acknowledged"); al.reload(true); }} /></Loading></div>;
}

function Versions({ id }: { id: string }) {
  const v = useAsync(() => api.versions(id), [id]);
  const [show, setShow] = useState<any>();
  return (
    <div className="panel"><Loading loading={v.loading} error={v.error}>
      <table className="t"><thead><tr><th>Version</th><th>Saved</th><th>By</th><th>Source</th><th>Comment</th><th /></tr></thead>
        <tbody>{(v.data || []).map((x: any) => <tr key={x.version}><td>v{x.version}</td><td>{fmtTime(x.created_at)}</td><td>{x.created_by || "–"}</td><td>{x.source}</td><td>{x.comment || "–"}</td>
          <td className="num"><button className="btn sm" onClick={() => setShow(x)}>View</button></td></tr>)}</tbody></table>
      {show && <Modal title={`Version ${show.version}`} onClose={() => setShow(undefined)} wide><pre className="code">{show.config_yaml}</pre></Modal>}
    </Loading></div>
  );
}

function YamlView({ id }: { id: string }) {
  const y = useAsync(() => api.reconYaml(id), [id]);
  return <div className="panel"><Loading loading={y.loading} error={y.error}>
    <div className="row" style={{ marginBottom: 10 }}><span className="muted">Current version as YAML. Use Edit to change it in the form.</span><span className="spacer" />
      <button className="btn sm" onClick={() => navigator.clipboard.writeText(y.data.config)}>Copy</button></div>
    <pre className="code">{y.data?.config}</pre></Loading></div>;
}
