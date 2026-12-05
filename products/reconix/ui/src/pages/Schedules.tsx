import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { Page } from "../components/Page";
import { Empty, Field, KeyValues, Loading, Modal, Pill, Spinner, TagInput, errText, fmtTime, useAsync, useToast } from "../components/ui";

const PRESETS = [
  { label: "Every day at 06:00", cron: "0 6 * * *" },
  { label: "Weekdays at 06:30", cron: "30 6 * * 1-5" },
  { label: "Every 2 hours", cron: "0 */2 * * *" },
  { label: "Every hour", cron: "0 * * * *" },
  { label: "First day of the month at 07:00", cron: "0 7 1 * *" },
  { label: "Mondays at 08:00", cron: "0 8 * * 1" },
];
const ZONES = ["Africa/Lagos", "Africa/Nairobi", "Africa/Johannesburg", "Africa/Accra", "Europe/London", "UTC", "America/New_York", "Asia/Dubai"];

export function ScheduleEditor({ reconId, initial, params, onClose, onSaved }: any) {
  const toast = useToast();
  const [s, setS] = useState<any>(initial || { cron: "0 6 * * *", timezone: "Africa/Lagos", overlap: "skip", catchup: false, enabled: true, params: {}, skip_dates: [] });
  const [check, setCheck] = useState<any>();
  const [busy, setBusy] = useState(false);
  const c = (p: any) => setS({ ...s, ...p });
  useEffect(() => {
    const t = setTimeout(() => api.cronValidate(s.cron, s.timezone, 5).then(setCheck).catch((e) => setCheck({ valid: false, error: errText(e) })), 300);
    return () => clearTimeout(t);
  }, [s.cron, s.timezone]);
  const save = async () => {
    setBusy(true);
    const body = { name: s.name, cron: s.cron, timezone: s.timezone, params: s.params, overlap: s.overlap, catchup: s.catchup, skip_dates: s.skip_dates, enabled: s.enabled };
    try { initial ? await api.updateSchedule(initial.schedule_id, body) : await api.createSchedule(reconId, body); toast(initial ? "Schedule updated" : "Schedule added"); onSaved(); }
    catch (e) { toast(errText(e), true); } finally { setBusy(false); }
  };
  return (
    <Modal title={initial ? "Edit schedule" : `Schedule ${reconId}`} onClose={onClose} footer={<><button className="btn ghost" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || check?.valid === false} onClick={save}>{busy && <Spinner />}{initial ? "Save schedule" : "Add schedule"}</button></>}>
      <div className="stack">
        <div className="chips">{PRESETS.map((p) => <span key={p.cron} className={`chip click ${s.cron === p.cron ? "on" : ""}`} onClick={() => c({ cron: p.cron })}>{p.label}</span>)}</div>
        <div className="form-grid">
          <Field label="Cron expression" required help="minute hour day-of-month month day-of-week"><input className="code" value={s.cron} onChange={(e) => c({ cron: e.target.value })} /></Field>
          <Field label="Time zone"><select value={s.timezone} onChange={(e) => c({ timezone: e.target.value })}>{[...new Set([s.timezone, ...ZONES])].map((z) => <option key={z}>{z}</option>)}</select></Field>
          <Field label="Name"><input value={s.name || ""} onChange={(e) => c({ name: e.target.value })} placeholder="Weekday morning run" /></Field>
        </div>
        {check && (check.valid ? <div className="notice info">Next runs: {check.next.map((t: string) => new Date(t).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })).join(" · ")}</div>
          : <div className="notice bad">{check.error}</div>)}
        <div className="form-grid">
          <Field label="If the previous run is still going"><select value={s.overlap} onChange={(e) => c({ overlap: e.target.value })}><option value="skip">Skip this run</option><option value="queue">Queue it anyway</option></select></Field>
          <Field label="After downtime"><select value={String(s.catchup)} onChange={(e) => c({ catchup: e.target.value === "true" })}><option value="false">Run once for the latest missed time</option><option value="true">Run every missed time</option></select></Field>
          <Field label="Skip these dates (holidays)" className="wide"><TagInput value={s.skip_dates || []} onChange={(skip_dates) => c({ skip_dates })} placeholder="2026-12-25" /></Field>
        </div>
        <Field label="Run parameters" help={`Defaults: ${Object.entries(params || {}).map(([k, v]) => `${k} = ${v}`).join(", ") || "none"}. Scheduled runs also receive scheduled_at.`}>
          <KeyValues value={s.params || {}} onChange={(p) => c({ params: p })} keyOptions={Object.keys(params || {})} />
        </Field>
      </div>
    </Modal>
  );
}

export function ScheduleList({ reconId, params }: { reconId?: string; params?: any }) {
  const toast = useToast();
  const list = useAsync(() => api.schedules({ recon_id: reconId }), [reconId], { poll: 30000 });
  const [edit, setEdit] = useState<any>(null);
  const act = async (fn: () => Promise<any>, msg: string) => { try { await fn(); toast(msg); list.reload(true); } catch (e) { toast(errText(e), true); } };
  return (
    <div className="panel">
      {reconId && <div className="panel-head"><h2>Schedules</h2><button className="btn primary" onClick={() => setEdit({})}>Add schedule</button></div>}
      <Loading loading={list.loading && !list.data} error={list.error}>
        {(list.data || []).length === 0 ? <Empty title="No schedules">{reconId ? "Add a schedule to run this reconciliation automatically." : "Open a reconciliation to schedule it."}</Empty> : (
          <div className="tablewrap"><table className="t">
            <thead><tr>{!reconId && <th>Reconciliation</th>}<th>Schedule</th><th>Next run</th><th>Last result</th><th>Status</th><th /></tr></thead>
            <tbody>{(list.data || []).map((s: any) => (
              <tr key={s.schedule_id}>
                {!reconId && <td><Link to={`/recons/${s.recon_id}?tab=schedules`}>{s.recon_id}</Link></td>}
                <td>{s.name}<div className="muted small"><code>{s.cron}</code> · {s.timezone}{s.skip_dates?.length ? ` · ${s.skip_dates.length} skipped dates` : ""}</div></td>
                <td>{s.next_run_local ? new Date(s.next_run_local).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "–"}</td>
                <td className="small">{s.last_outcome || "–"}{s.last_run_id && <div><Link to={`/runs/${s.last_run_id}`}>{fmtTime(s.last_fired_at)}</Link></div>}</td>
                <td><Pill status={s.enabled ? "enabled" : "paused"} /></td>
                <td className="num"><div className="row end">
                  <button className="btn sm" onClick={() => act(() => api.triggerSchedule(s.schedule_id), "Run queued")}>Run now</button>
                  <button className="btn sm" onClick={() => act(() => s.enabled ? api.disableSchedule(s.schedule_id) : api.enableSchedule(s.schedule_id), s.enabled ? "Schedule paused" : "Schedule resumed")}>{s.enabled ? "Pause" : "Resume"}</button>
                  <button className="btn sm" onClick={() => setEdit(s)}>Edit</button>
                  <button className="btn sm danger" onClick={() => confirm("Delete this schedule?") && act(() => api.deleteSchedule(s.schedule_id), "Schedule deleted")}>Delete</button>
                </div></td>
              </tr>))}</tbody></table></div>)}
      </Loading>
      {edit && <ScheduleEditor reconId={reconId || edit.recon_id} initial={edit.schedule_id ? edit : undefined} params={params} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); list.reload(true); }} />}
    </div>
  );
}

export default function Schedules() {
  return <Page title="Schedules"><ScheduleList /></Page>;
}
