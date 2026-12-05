import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { NexusMark } from "../components/icons";
import { Field as F, useToast } from "../components/ui";
import { api, money } from "../lib/api";
import * as store from "../lib/fieldstore";

const naira = (v: number) => money(v, "NGN", true);
type Profile = { agent: any; org: string; today: { open: number; done: number; recovered_minor: number } };
type Job = { id: string; data: Record<string, any> };
const RESULTS: [string, string, string][] = [
  ["theft_confirmed", "Theft or bypass found", "Bypass cable, bridged terminals, tampered seal or magnet"],
  ["faulty_meter", "Meter faulty", "Not recording correctly, but no sign of interference"],
  ["no_issue", "No issue found", "Meter, seals and wiring as they should be"],
  ["no_access", "Couldn't get access", "Premises locked, refused entry or meter not found"],
];

export function FieldApp() {
  const toast = useToast();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [needLogin, setNeedLogin] = useState(false);
  const [online, setOnline] = useState(navigator.onLine);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState(0);
  const [last, setLast] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<Job | null>(null);

  const refresh = useCallback(async () => {
    const all = await store.docs("inspections");
    all.sort((a, b) => (+!!a.data.submitted - +!!b.data.submitted) || ((b.data.expected_minor || 0) - (a.data.expected_minor || 0)));
    setJobs(all);
    setPending(await store.pendingCount());
    setPendingIds(await store.pendingDocIds());
    setLast(await store.lastSync());
  }, []);
  const loadProfile = useCallback(async () => {
    try {
      const p = await api.get<Profile>("/api/c/field/me");
      setProfile(p);
      await store.meta.set("profile", p);
    } catch (e: any) {
      const cached = await store.meta.get("profile");
      if (cached) setProfile(cached);
      else if (navigator.onLine) setNeedLogin(true);
      if (e.message && !cached && navigator.onLine) toast(e.message, true);
    }
  }, [toast]);

  const doSync = useCallback(async (quiet = false) => {
    if (!navigator.onLine) { if (!quiet) toast("No signal. Your results are saved on this phone and will send when you're back online."); return; }
    setBusy(true);
    try {
      const r = await store.sync();
      if (!quiet) toast(`Sent ${r.pushed} change${r.pushed === 1 ? "" : "s"}, received ${r.pulled} job update${r.pulled === 1 ? "" : "s"}${r.rejected ? `. ${r.rejected} rejected: check the phone's date and time` : ""}`);
      loadProfile();
    } catch (e: any) { if (!quiet) toast(e.message, true); } finally { setBusy(false); refresh(); }
  }, [refresh, toast, loadProfile]);
  useEffect(() => { loadProfile(); refresh().then(() => { if (navigator.onLine) doSync(true); }); }, [loadProfile, refresh, doSync]);
  useEffect(() => {
    const on = () => { setOnline(true); doSync(true); };
    const off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    const t = window.setInterval(() => navigator.onLine && doSync(true), 60000);
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); window.clearInterval(t); };
  }, [doSync]);

  if (needLogin) return <div className="fapp"><main><div className="note warn">Sign in to use the inspection app. <Link to="/login?next=/field">Sign in</Link></div></main></div>;
  if (!profile) return <div className="fapp"><main className="muted">Opening…</main></div>;
  const todo = jobs.filter((j) => !j.data.submitted);
  return (
    <div className="fapp">
      <header>
        <div className="row" style={{ gap: 8 }}><NexusMark size={26} /><div><b style={{ display: "block", lineHeight: 1.1 }}>{profile.agent.name}</b><span className="small muted">{profile.agent.code} · {profile.agent.zone || profile.org}</span></div></div>
        <div className="row" style={{ gap: 10 }}>
          <span className={`netstate ${online ? "" : "off"}`}>{online ? "Online" : "Offline"}</span>
          <button className="btn sm" disabled={busy} onClick={() => doSync()}>{busy ? "Syncing…" : pending ? `Send (${pending})` : "Sync"}</button>
        </div>
      </header>
      <main>
        {open ? <Inspect job={open} onDone={() => { setOpen(null); refresh(); if (navigator.onLine) doSync(true); }} /> : <>
          <div className="today">
            <div><b>{todo.length}</b><span>jobs to do</span></div>
            <div><b>{profile.today.done}</b><span>done today</span></div>
            <div><b>{pending}</b><span>changes to send</span></div>
          </div>
          <p className="small muted" style={{ margin: "0 0 12px" }}>{last ? `Last synced ${new Date(last).toLocaleString()}` : "Not synced on this phone yet"}. Jobs and results stay on this phone, so you can work without signal.</p>
          {!jobs.length ? <p className="muted" style={{ textAlign: "center", padding: 24 }}>No jobs assigned to you yet. Sync when you have signal to receive them.</p> :
            <div>{jobs.map((j) => {
              const tag = !j.data.submitted ? (j.data.result ? ["Draft", "yellow"] : ["To do", ""]) : pendingIds.has(j.id) ? ["Waiting to send", "yellow"] : ["Sent", "green"];
              return (
                <button key={j.id} className="item" onClick={() => setOpen(j)}>
                  <div className="row between"><b>{j.data.customer || j.data.meter_no}</b><span className={`tag ${tag[1]}`}>{tag[0]}</span></div>
                  <div className="small muted">Meter {j.data.meter_no} · {j.data.zone} · up to {naira(j.data.expected_minor || 0)} to recover</div>
                  <div className="small" style={{ marginTop: 2 }}>{(j.data.reason || "").split(";")[0]}</div>
                </button>);
            })}</div>}
          <p className="small muted" style={{ marginTop: 24, textAlign: "center" }}>Install: open your browser menu and tap "Add to home screen". <button className="linkbtn small" onClick={async () => { await api.post("/api/auth/logout").catch(() => {}); location.href = "/login?next=/field"; }}>Sign out</button></p>
        </>}
      </main>
    </div>
  );
}

function Inspect({ job, onDone }: { job: Job; onDone: () => void }) {
  const toast = useToast();
  const locked = !!job.data.submitted;
  const [d, setD] = useState<any>({ result: "", findings: "", recovered: job.data.recovered_minor ? job.data.recovered_minor / 100 : "", ...job.data });
  const [gps, setGps] = useState(d.lat ? `${(+d.lat).toFixed(5)}, ${(+d.lon).toFixed(5)}` : "Location not recorded yet");
  const [photo, setPhoto] = useState<string | null>(null);
  const set = (k: string, v: any) => setD((x: any) => ({ ...x, [k]: v }));
  const locate = useCallback(() => {
    if (!navigator.geolocation) return setGps("This phone can't share its location");
    setGps("Finding your location…");
    navigator.geolocation.getCurrentPosition(
      (p) => { setD((x: any) => ({ ...x, lat: +p.coords.latitude.toFixed(6), lon: +p.coords.longitude.toFixed(6), accuracy_m: Math.round(p.coords.accuracy) }));
        setGps(`${p.coords.latitude.toFixed(5)}, ${p.coords.longitude.toFixed(5)} (±${Math.round(p.coords.accuracy)} m)`); },
      () => setGps("Location not available. Turn on location and try again."), { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  }, []);
  useEffect(() => { if (!d.lat && !locked) locate(); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  async function onPhoto(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    set("photo_hash", await store.hashFile(f));
    setPhoto(URL.createObjectURL(f));
  }
  async function save(submit: boolean) {
    if (submit && !d.result) return toast("Choose what you found.", true);
    if (submit && d.result === "theft_confirmed" && !d.findings.trim()) return toast("Describe what you found so it can be back-billed.", true);
    const out: Record<string, unknown> = { result: d.result, findings: d.findings, lat: d.lat, lon: d.lon, accuracy_m: d.accuracy_m, photo_hash: d.photo_hash,
      recovered_minor: d.result === "theft_confirmed" && d.recovered !== "" ? Math.round(+d.recovered * 100) : 0 };
    if (submit) Object.assign(out, { submitted: true, done_at: new Date().toISOString() });
    const changed: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(out)) if (v !== undefined && JSON.stringify(job.data[k]) !== JSON.stringify(v)) changed[k] = v;
    if (Object.keys(changed).length) await store.setFields("inspections", job.id, changed);
    onDone();
  }
  const maps = job.data.meter_lat ? `https://www.google.com/maps/dir/?api=1&destination=${job.data.meter_lat},${job.data.meter_lon}` : null;
  return (
    <form onSubmit={(e) => { e.preventDefault(); save(true); }}>
      <div className="row between" style={{ marginBottom: 12 }}>
        <button type="button" className="linkbtn" onClick={onDone}>Back</button>
        {locked && <span className="tag green">Submitted</span>}
      </div>
      <h2 style={{ marginBottom: 4 }}>{job.data.customer}</h2>
      <p className="muted small" style={{ marginBottom: 10 }}>Job {job.data.code} · meter {job.data.meter_no} · band {job.data.tariff} · {job.data.zone}</p>
      <div className="note" style={{ marginBottom: 14 }}><b>Why you're going:</b> {job.data.reason}</div>
      {maps && <p><a className="btn ghost sm" href={maps} target="_blank" rel="noreferrer">Directions to the meter</a></p>}
      <F label="What did you find?">
        <div className="stack" style={{ gap: 6 }}>{RESULTS.map(([k, l, hint]) => (
          <label key={k} className={`choice ${d.result === k ? "on" : ""}`} style={{ marginBottom: 0 }}>
            <input type="radio" name="result" disabled={locked} checked={d.result === k} onChange={() => set("result", k)} />
            <div><b>{l}</b><small>{hint}</small></div>
          </label>))}</div>
      </F>
      <F label="Details"><textarea disabled={locked} value={d.findings} onChange={(e) => set("findings", e.target.value)} placeholder="What you saw, what you did, who was present" /></F>
      {d.result === "theft_confirmed" && <F label="Amount agreed or paid on the spot (₦)" hint="Leave empty if billing will calculate it."><input inputMode="decimal" disabled={locked} value={d.recovered} onChange={(e) => set("recovered", e.target.value)} /></F>}
      <F label="Your location"><div className="row between"><span className="small">{gps}</span>{!locked && <button type="button" className="btn sm ghost" onClick={locate}>Retry</button>}</div></F>
      <F label="Photo of the meter (optional)" hint="The photo stays on this phone. Only its fingerprint is sent, to show it was taken for this job.">
        <input type="file" accept="image/*" capture="environment" disabled={locked} onChange={onPhoto} />
        {photo && <img src={photo} alt="Meter" style={{ marginTop: 8, maxWidth: "100%", borderRadius: 4 }} />}
        {!photo && d.photo_hash && <span className="small muted">Photo fingerprint saved</span>}
      </F>
      {!locked ? <div className="stack" style={{ gap: 8 }}>
        <button className="btn primary bigbtn">Submit result</button>
        <button type="button" className="btn ghost" onClick={() => save(false)}>Save draft</button>
      </div> : <p className="small muted">Submitted results can't be edited here. Ask your supervisor if something needs correcting.</p>}
    </form>
  );
}
