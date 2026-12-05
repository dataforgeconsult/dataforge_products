import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Beacon } from "../components/icons";
import { Field as F, Tabs, Tag, useToast } from "../components/ui";
import { ago } from "../lib/api";
import * as store from "../lib/fieldstore";
import { useSession } from "../lib/session";

type Coll = "inspections" | "listings" | "tickets";
const ZONES = ["Ikoyi", "Victoria Island", "Lekki Phase 1", "Lekki", "Ajah", "Ikeja GRA", "Ikeja", "Yaba", "Surulere", "Gbagada", "Magodo", "Maitama", "Asokoro", "Wuse 2", "Gwarinpa", "Jabi"];

export function FieldApp() {
  const { me } = useSession();
  const toast = useToast();
  const [online, setOnline] = useState(navigator.onLine);
  const [tab, setTab] = useState<Coll>("inspections");
  const [items, setItems] = useState<{ id: string; data: any }[]>([]);
  const [pending, setPending] = useState(0);
  const [last, setLast] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [edit, setEdit] = useState<{ id: string; data: any } | null>(null);

  const refresh = useCallback(async () => {
    setItems(await store.docs(tab));
    setPending(await store.pendingCount());
    setLast(await store.lastSync());
  }, [tab]);
  useEffect(() => { refresh(); }, [refresh]);
  const doSync = useCallback(async (quiet = false) => {
    if (!navigator.onLine) { if (!quiet) toast("You're offline. Changes are saved on this device and will sync later."); return; }
    setBusy(true);
    try {
      const r = await store.sync();
      if (!quiet) toast(`Synced: ${r.pushed} change${r.pushed === 1 ? "" : "s"} sent, ${r.pulled} record${r.pulled === 1 ? "" : "s"} updated${r.superseded ? `, ${r.superseded} older edits superseded` : ""}`);
    } catch (e: any) { if (!quiet) toast(e.message, true); } finally { setBusy(false); refresh(); }
  }, [refresh, toast]);
  useEffect(() => {
    const on = () => { setOnline(true); doSync(true); };
    const off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    const t = window.setInterval(() => navigator.onLine && doSync(true), 60000);
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); window.clearInterval(t); };
  }, [doSync]);

  if (!me?.org?.modules.includes("sync")) return <div className="content"><p>Field sync isn't part of your plan. <Link to="/app">Back to workspace</Link></p></div>;
  return (
    <div style={{ maxWidth: 560, margin: "0 auto", minHeight: "100vh", background: "var(--paper)" }}>
      <header className="row between" style={{ padding: "14px 16px", borderBottom: "1px solid var(--line)", position: "sticky", top: 0, background: "var(--paper)", zIndex: 5 }}>
        <Link to="/app" className="row" style={{ gap: 8, color: "var(--ink)" }}><Beacon size={26} /><b>Field app</b></Link>
        <div className="row" style={{ gap: 8 }}>
          <Tag tone={online ? "green" : "yellow"}><i className="dot" />{online ? "Online" : "Offline"}</Tag>
          <button className="btn sm" disabled={busy} onClick={() => doSync()}>{busy ? "Syncing…" : `Sync${pending ? ` (${pending})` : ""}`}</button>
        </div>
      </header>
      <div style={{ padding: 16 }}>
        <p className="small muted">{me.user?.email} · last synced {ago(last)}{pending ? ` · ${pending} change${pending === 1 ? "" : "s"} waiting` : ""}</p>
        <Tabs tabs={[{ id: "inspections", label: "Inspections" }, { id: "listings", label: "Listings" }, { id: "tickets", label: "Complaints" }]} value={tab} onChange={(t) => { setTab(t); setEdit(null); }} />
        {edit ? <Editor coll={tab} item={edit} onDone={() => { setEdit(null); refresh(); if (navigator.onLine) doSync(true); }} /> : <>
          <button className="btn primary" style={{ width: "100%", justifyContent: "center", marginBottom: 14 }} onClick={() => setEdit({ id: `${tab.slice(0, 3)}-${Date.now().toString(36)}`, data: {} })}>
            New {tab === "tickets" ? "complaint" : tab.slice(0, -1)}</button>
          {!items.length ? <p className="muted" style={{ textAlign: "center", padding: 24 }}>Nothing captured yet on this device.</p> :
            <div className="panel">{items.map((i) => (
              <button key={i.id} onClick={() => setEdit(i)} style={{ display: "block", width: "100%", textAlign: "left", background: "none", border: 0, borderBottom: "1px solid var(--line-2)", padding: "12px 14px", cursor: "pointer", font: "inherit" }}>
                <b>{i.data.property || i.data.name || i.data.text?.slice(0, 48) || i.id}</b>
                <div className="small muted">{[i.data.zone, i.data.condition, i.data.ticket_number && `ticket #${i.data.ticket_number}`, i.data.complete ? "submitted" : "draft"].filter(Boolean).join(" · ")}</div>
              </button>))}</div>}
        </>}
      </div>
    </div>
  );
}

function Editor({ coll, item, onDone }: { coll: Coll; item: { id: string; data: any }; onDone: () => void }) {
  const [d, setD] = useState<any>({ ...item.data });
  const set = (k: string) => (e: any) => setD({ ...d, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.type === "number" ? (e.target.value === "" ? "" : +e.target.value) : e.target.value });
  async function save(submit: boolean) {
    const changed: Record<string, unknown> = {};
    for (const [k, v] of Object.entries({ ...d, ...(submit ? { complete: true } : {}) })) if (item.data[k] !== v) changed[k] = v;
    if (Object.keys(changed).length) await store.setFields(coll, item.id, changed);
    onDone();
  }
  async function locate() {
    navigator.geolocation?.getCurrentPosition((p) => setD({ ...d, lat: +p.coords.latitude.toFixed(6), lon: +p.coords.longitude.toFixed(6) }));
  }
  return (
    <form onSubmit={(e) => { e.preventDefault(); save(true); }}>
      {coll === "inspections" && <>
        <F label="Property"><input required value={d.property || ""} onChange={set("property")} /></F>
        <F label="Zone"><select value={d.zone || ""} onChange={set("zone")}><option value="">Choose</option>{ZONES.map((z) => <option key={z}>{z}</option>)}</select></F>
        <F label="Condition"><select value={d.condition || ""} onChange={set("condition")}><option value="">Choose</option>{["excellent", "good", "fair", "poor"].map((c) => <option key={c}>{c}</option>)}</select></F>
        <label className="check" style={{ marginBottom: 14 }}><input type="checkbox" checked={!!d.occupied} onChange={set("occupied")} />Occupied at time of visit</label>
        <F label="Notes"><textarea value={d.notes || ""} onChange={set("notes")} /></F>
      </>}
      {coll === "listings" && <>
        <F label="Property name"><input required value={d.name || ""} onChange={set("name")} /></F>
        <F label="Address"><input value={d.address || ""} onChange={set("address")} /></F>
        <div className="grid2">
          <F label="Zone"><select value={d.zone || ""} onChange={set("zone")}><option value="">Choose</option>{ZONES.map((z) => <option key={z}>{z}</option>)}</select></F>
          <F label="Type"><select value={d.property_type || "flat"} onChange={set("property_type")}>{["flat", "terrace", "detached", "land", "commercial"].map((t) => <option key={t}>{t}</option>)}</select></F>
          <F label="Size (m²)"><input type="number" value={d.size_m2 ?? ""} onChange={set("size_m2")} /></F>
          <F label="Bedrooms"><input type="number" value={d.bedrooms ?? ""} onChange={set("bedrooms")} /></F>
          <F label="Asking price (₦)"><input type="number" value={d.price ?? ""} onChange={set("price")} /></F>
          <F label="Location">{d.lat ? <span className="small">{d.lat}, {d.lon}</span> : <button type="button" className="btn sm ghost" onClick={locate}>Use my location</button>}</F>
        </div>
      </>}
      {coll === "tickets" && <>
        <F label="What's the problem?"><textarea required value={d.text || ""} onChange={set("text")} /></F>
        <div className="grid2">
          <F label="Unit"><input value={d.unit_code || ""} onChange={set("unit_code")} /></F>
          <F label="Tenant phone"><input value={d.reporter || ""} onChange={set("reporter")} /></F>
        </div>
      </>}
      <div className="row between" style={{ marginTop: 6 }}>
        <button type="button" className="btn ghost" onClick={onDone}>Cancel</button>
        <div className="row">
          {item.data && Object.keys(item.data).length > 0 && <button type="button" className="btn danger" onClick={async () => { await store.remove(coll, item.id); onDone(); }}>Delete</button>}
          <button type="button" className="btn ghost" onClick={() => save(false)}>Save draft</button>
          <button className="btn primary">{d.complete ? "Save" : "Submit"}</button>
        </div>
      </div>
      <p className="small muted" style={{ marginTop: 12 }}>Saved on this device straight away. Submitted listings go to entity resolution and complaints become maintenance tickets when you sync.</p>
    </form>
  );
}
