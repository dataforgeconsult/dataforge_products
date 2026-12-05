import React from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { Page } from "../components/Page";
import { BalanceBar, Empty, Loading, Pill, ago, errText, fmtDur, fmtNum, fmtPct, fmtTime, parseTs, useAsync, useToast } from "../components/ui";

export function firstLeg(run: any) {
  const legs = run?.summary?.legs || {};
  const k = Object.keys(legs)[0];
  return k ? legs[k] : null;
}

export default function Dashboard() {
  const nav = useNavigate();
  const toast = useToast();
  const runs = useAsync(() => api.runs({ limit: 200 }), [], { poll: 10000 });
  const recons = useAsync(() => api.recons(), []);
  const scheds = useAsync(() => api.schedules({ enabled: true }), [], { poll: 30000 });
  const alerts = useAsync(() => api.alerts({ unacked_only: true, limit: 8 }), [], { poll: 30000 });
  const day = Date.now() - 86400000;
  const recent = (runs.data || []).filter((r: any) => (parseTs(r.created_at)?.getTime() || 0) > day);
  const by = (s: string) => recent.filter((r: any) => r.status === s).length;
  const active = (runs.data || []).filter((r: any) => ["RUNNING", "QUEUED", "CANCEL_REQUESTED"].includes(r.status));
  const failed = (runs.data || []).filter((r: any) => r.status === "FAILED").slice(0, 5);
  const upcoming = [...(scheds.data || [])].filter((s: any) => s.next_run_at).sort((a: any, b: any) => a.next_run_at.localeCompare(b.next_run_at)).slice(0, 6);
  const resume = async (rid: string) => {
    try { await api.resume(rid); toast("Run queued to resume from its last completed stage"); runs.reload(true); } catch (e) { toast(errText(e), true); }
  };
  return (
    <Page title="Overview" actions={<><Link className="btn" to="/connections">Connections</Link><Link className="btn primary" to="/recons/new">Onboard reconciliation</Link></>}>
      <div className="panel">
        <div className="grid4">
          <div className="figure ok"><div className="v">{fmtNum(by("COMPLETED"))}</div><div className="l">Runs completed in the last 24 h</div></div>
          <div className={`figure ${by("FAILED") ? "bad" : ""}`}><div className="v">{fmtNum(by("FAILED"))}</div><div className="l">Runs failed in the last 24 h</div></div>
          <div className="figure"><div className="v">{fmtNum(active.length)}</div><div className="l">Running or queued now</div></div>
          <div className={`figure ${(alerts.data || []).length ? "warn" : ""}`}><div className="v">{fmtNum((alerts.data || []).length)}</div><div className="l">Open alerts · {fmtNum((recons.data || []).filter((r: any) => r.active).length)} active recons</div></div>
        </div>
      </div>

      {failed.length > 0 && (
        <div className="panel">
          <div className="panel-head"><h2>Needs attention</h2><Link to="/runs?status=FAILED">All failed runs</Link></div>
          <table className="t"><tbody>
            {failed.map((r: any) => (
              <tr key={r.run_id}>
                <td><Link to={`/runs/${r.run_id}`}>{r.recon_id}</Link><div className="muted small">{r.business_date || "–"} · attempt {r.attempt} · {ago(r.ended_at || r.created_at)}</div></td>
                <td className="small" style={{ maxWidth: 520 }}>{(r.error || "").slice(0, 180)}</td>
                <td className="num"><button className="btn sm" onClick={() => resume(r.run_id)}>Resume</button></td>
              </tr>
            ))}
          </tbody></table>
        </div>
      )}

      <div className="split">
        <div className="panel">
          <div className="panel-head"><h2>Recent runs</h2><Link to="/runs">All runs</Link></div>
          <Loading loading={runs.loading && !runs.data} error={runs.error}>
            {(runs.data || []).length === 0 ? <Empty title="No runs yet" action={<Link className="btn" to="/recons">Run a reconciliation</Link>}>Runs appear here as soon as they are triggered or scheduled.</Empty> : (
              <table className="t"><thead><tr><th>Recon</th><th>Status</th><th>First leg</th><th className="num">Match</th><th className="num">Took</th></tr></thead>
                <tbody>{(runs.data || []).slice(0, 10).map((r: any) => {
                  const l = firstLeg(r);
                  return (
                    <tr key={r.run_id} className="click" onClick={() => nav(`/runs/${r.run_id}`)}>
                      <td>{r.recon_id}<div className="muted small">{fmtTime(r.created_at)}</div></td>
                      <td><Pill status={r.status} /></td>
                      <td>{l ? <BalanceBar m={l} compact /> : <span className="muted small">{r.current_stage || "–"}</span>}</td>
                      <td className="num">{l ? fmtPct(l.match_rate_forward, 1) : "–"}</td>
                      <td className="num">{fmtDur(r.duration_seconds)}</td>
                    </tr>
                  );
                })}</tbody></table>
            )}
          </Loading>
        </div>
        <div className="stack">
          <div className="panel">
            <div className="panel-head"><h2>Next scheduled runs</h2><Link to="/schedules">Schedules</Link></div>
            {upcoming.length === 0 ? <p className="muted">No enabled schedules.</p> : (
              <table className="t"><tbody>{upcoming.map((s: any) => (
                <tr key={s.schedule_id}><td><Link to={`/recons/${s.recon_id}`}>{s.recon_id}</Link><div className="muted small">{s.name}</div></td>
                  <td className="num">{s.next_run_local ? new Date(s.next_run_local).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit", day: "numeric", month: "short" }) : "–"}<div className="muted small">{s.timezone}</div></td></tr>
              ))}</tbody></table>
            )}
          </div>
          <div className="panel">
            <div className="panel-head"><h2>Open alerts</h2><Link to="/alerts">All alerts</Link></div>
            {(alerts.data || []).length === 0 ? <p className="muted">No open alerts.</p> : (
              <table className="t"><tbody>{(alerts.data || []).map((a: any) => (
                <tr key={a.id}><td><Pill status={a.severity} /></td><td>{a.message}<div className="muted small"><Link to={`/recons/${a.recon_id}`}>{a.recon_id}</Link> · {ago(a.created_at)}</div></td></tr>
              ))}</tbody></table>
            )}
          </div>
        </div>
      </div>
    </Page>
  );
}
