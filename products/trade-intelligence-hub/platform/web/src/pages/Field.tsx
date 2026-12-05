import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { TradeMark } from "../components/icons";
import { Field as F, useToast } from "../components/ui";
import { api, money } from "../lib/api";

const naira = (v: number) => money(v, "NGN", true);
import * as store from "../lib/fieldstore";

type Profile = { agent: any; region: string; products: { sku: string; name: string; price_minor: number }[]; today: any; org: string };
const TYPES = [["kiosk", "Kiosk"], ["table", "Table / stall"], ["shop", "Shop"], ["supermarket", "Supermarket"], ["wholesaler", "Wholesaler"]];

export function FieldApp() {
  const toast = useToast();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [needLogin, setNeedLogin] = useState(false);
  const [online, setOnline] = useState(navigator.onLine);
  const [items, setItems] = useState<{ id: string; data: any }[]>([]);
  const [status, setStatus] = useState<Record<string, any>>({});
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState(0);
  const [last, setLast] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [edit, setEdit] = useState<{ id: string; data: any } | null>(null);

  const refresh = useCallback(async () => {
    setItems(await store.docs("captures"));
    setPending(await store.pendingCount());
    setPendingIds(await store.pendingDocIds());
    setStatus(await store.serverStatus());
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
  useEffect(() => { loadProfile(); refresh(); }, [loadProfile, refresh]);

  const doSync = useCallback(async (quiet = false) => {
    if (!navigator.onLine) { if (!quiet) toast("No signal. Everything is saved on this phone and will send when you're back online."); return; }
    setBusy(true);
    try {
      const r = await store.sync();
      if (!quiet) toast(`Sent ${r.pushed} change${r.pushed === 1 ? "" : "s"}${r.flagged ? `. ${r.flagged} capture${r.flagged === 1 ? " needs" : "s need"} a supervisor's check` : ""}${r.rejected ? `. ${r.rejected} rejected: check the phone's date and time` : ""}`);
      loadProfile();
    } catch (e: any) { if (!quiet) toast(e.message, true); } finally { setBusy(false); refresh(); }
  }, [refresh, toast, loadProfile]);
  useEffect(() => {
    const on = () => { setOnline(true); doSync(true); };
    const off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    const t = window.setInterval(() => navigator.onLine && doSync(true), 60000);
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); window.clearInterval(t); };
  }, [doSync]);

  if (needLogin) return (
    <div className="fapp"><main><div className="note warn">Sign in to use the field app. <Link to="/login?next=/field">Sign in</Link></div></main></div>
  );
  if (!profile) return <div className="fapp"><main className="muted">Opening…</main></div>;
  const today0 = new Date(); today0.setHours(0, 0, 0, 0);
  const todays = items.filter((i) => i.data.submitted && i.data.captured_at && new Date(i.data.captured_at) >= today0);
  return (
    <div className="fapp">
      <header>
        <div className="row" style={{ gap: 8 }}><TradeMark size={26} /><div><b style={{ display: "block", lineHeight: 1.1 }}>{profile.agent.name}</b><span className="small muted">{profile.agent.code} · {profile.region || profile.org}</span></div></div>
        <div className="row" style={{ gap: 10 }}>
          <span className={`netstate ${online ? "" : "off"}`}>{online ? "Online" : "Offline"}</span>
          <button className="btn sm" disabled={busy} onClick={() => doSync()}>{busy ? "Sending…" : pending ? `Send (${pending})` : "Sync"}</button>
        </div>
      </header>
      <main>
        {edit ? <Capture item={edit} products={profile.products} onDone={() => { setEdit(null); refresh(); if (navigator.onLine) doSync(true); }} /> : <>
          <div className="today">
            <div><b>{todays.length}</b><span>visits today</span></div>
            <div><b>{naira(todays.reduce((a, i) => a + (i.data.lines || []).reduce((x: number, l: any) => x + l.qty * l.price_minor, 0), 0))}</b><span>ordered today</span></div>
            <div><b>{pending}</b><span>changes to send</span></div>
          </div>
          <button className="btn primary bigbtn" onClick={() => setEdit({ id: `cap-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`, data: {} })}>New visit</button>
          <p className="small muted" style={{ margin: "10px 0 16px" }}>{last ? `Last sent ${new Date(last).toLocaleString()}` : "Not synced on this phone yet"}. Visits are kept on this phone until they're sent.</p>
          {!items.length ? <p className="muted" style={{ textAlign: "center", padding: 24 }}>No visits on this phone yet.</p> :
            <div>{items.map((i) => {
              const st = status[i.id];
              const tag = !i.data.submitted ? ["Draft", ""] : pendingIds.has(i.id) ? ["Waiting to send", "yellow"] : st?.status === "flagged" ? ["Needs a check", "red"] : st ? ["Sent", "green"] : ["Sent", "green"];
              return (
                <button key={i.id} className="item" onClick={() => setEdit(i)}>
                  <div className="row between"><b>{i.data.retailer_name || "Unnamed outlet"}</b><span className={`tag ${tag[1]}`}>{tag[0]}</span></div>
                  <div className="small muted">{i.data.captured_at ? new Date(i.data.captured_at).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "time not recorded"} · {i.data.kind || "order"} · {(i.data.lines || []).length} product{(i.data.lines || []).length === 1 ? "" : "s"}{(i.data.scans || []).length ? ` · ${(i.data.scans || []).length} code${(i.data.scans || []).length === 1 ? "" : "s"} scanned` : ""}</div>
                </button>);
            })}</div>}
          <p className="small muted" style={{ marginTop: 24, textAlign: "center" }}>Install: open your browser menu and tap "Add to home screen". <button className="linkbtn small" onClick={async () => { await api.post("/api/auth/logout").catch(() => {}); location.href = "/login?next=/field"; }}>Sign out</button></p>
        </>}
      </main>
    </div>
  );
}

function Capture({ item, products, onDone }: { item: { id: string; data: any }; products: Profile["products"]; onDone: () => void }) {
  const toast = useToast();
  const [d, setD] = useState<any>({ kind: "order", captured_at: new Date().toISOString(), lines: [], scans: [], ...item.data });
  const [q, setQ] = useState("");
  const [gps, setGps] = useState<string>(d.lat ? `${d.lat.toFixed(5)}, ${d.lon.toFixed(5)} (±${Math.round(d.accuracy_m || 0)} m)` : "Finding your location…");
  const [code, setCode] = useState("");
  const [photo, setPhoto] = useState<string | null>(null);
  const scanInput = useRef<HTMLInputElement>(null);
  const locked = !!item.data.submitted;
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

  const qty = (sku: string) => d.lines.find((l: any) => l.sku === sku)?.qty || 0;
  function setQty(p: Profile["products"][number], n: number) {
    const lines = d.lines.filter((l: any) => l.sku !== p.sku);
    if (n > 0) lines.push({ sku: p.sku, qty: n, price_minor: p.price_minor });
    set("lines", lines);
  }
  async function onPhoto(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    set("photo_hash", await store.hashFile(f));
    setPhoto(URL.createObjectURL(f));
  }
  async function onScanPhoto(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    const BD = (window as any).BarcodeDetector;
    if (!BD) return toast("This phone's browser can't read codes from photos. Type the code instead.", true);
    try {
      const found = await new BD().detect(await createImageBitmap(f));
      if (!found.length) return toast("No code found in that photo. Try again closer, or type it.", true);
      addCode(found[0].rawValue);
    } catch { toast("Couldn't read that photo. Type the code instead.", true); }
  }
  function addCode(c: string) {
    const v = c.trim().toUpperCase();
    if (v && !d.scans.includes(v)) set("scans", [...d.scans, v]);
    setCode("");
  }
  async function save(submit: boolean) {
    if (submit && !d.retailer_name?.trim()) return toast("Enter the outlet's name.", true);
    if (submit && d.kind === "order" && !d.lines.length) return toast("Add at least one product to the order.", true);
    const next = { ...d, ...(submit ? { submitted: true, captured_at: d.captured_at || new Date().toISOString() } : {}) };
    const changed: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(next)) if (JSON.stringify(item.data[k]) !== JSON.stringify(v)) changed[k] = v;
    if (Object.keys(changed).length) await store.setFields("captures", item.id, changed);
    onDone();
  }
  const shown = products.filter((p) => !q || p.name.toLowerCase().includes(q.toLowerCase()));
  const total = d.lines.reduce((a: number, l: any) => a + l.qty * l.price_minor, 0);
  return (
    <form onSubmit={(e) => { e.preventDefault(); save(true); }}>
      <div className="row between" style={{ marginBottom: 12 }}>
        <button type="button" className="linkbtn" onClick={onDone}>Back</button>
        {locked && <span className="tag green">Submitted</span>}
      </div>
      <div className="seg" style={{ marginBottom: 14, width: "100%" }}>
        {[["order", "Order"], ["visit", "Visit only"], ["stock", "Stock count"]].map(([k, l]) => <button type="button" key={k} disabled={locked} aria-pressed={d.kind === k} onClick={() => set("kind", k)} style={{ flex: 1 }}>{l}</button>)}
      </div>
      <F label="Outlet name"><input required disabled={locked} value={d.retailer_name || ""} onChange={(e) => set("retailer_name", e.target.value)} placeholder="e.g. Iya Basira Stores" /></F>
      <div className="grid2">
        <F label="Owner's phone (optional)"><input type="tel" disabled={locked} value={d.retailer_phone || ""} onChange={(e) => set("retailer_phone", e.target.value)} /></F>
        <F label="Type"><select disabled={locked} value={d.retailer_type || ""} onChange={(e) => set("retailer_type", e.target.value)}><option value="">Choose</option>{TYPES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></F>
      </div>
      <F label="Location"><div className="row between"><span className="small">{gps}</span>{!locked && <button type="button" className="btn sm ghost" onClick={locate}>Retry</button>}</div></F>
      {d.kind !== "visit" && <F label={d.kind === "stock" ? "Units on the shelf" : `Products${total ? ` · ${naira(total)}` : ""}`}>
        {products.length > 6 && <input placeholder="Search products" value={q} onChange={(e) => setQ(e.target.value)} style={{ marginBottom: 8 }} />}
        <div className="lines">{shown.map((p) => (
          <div key={p.sku} className="line">
            <div><div style={{ fontWeight: 600, lineHeight: 1.25 }}>{p.name}</div><div className="small muted">{naira(p.price_minor)}</div></div>
            <div className="stepper">
              <button type="button" disabled={locked} onClick={() => setQty(p, Math.max(0, qty(p.sku) - 1))} aria-label={`One fewer ${p.name}`}>−</button>
              <input inputMode="numeric" disabled={locked} value={qty(p.sku) || ""} placeholder="0" onChange={(e) => setQty(p, Math.max(0, parseInt(e.target.value || "0", 10) || 0))} aria-label={`${p.name} quantity`} />
              <button type="button" disabled={locked} onClick={() => setQty(p, qty(p.sku) + 1)} aria-label={`One more ${p.name}`}>+</button>
            </div>
          </div>))}</div>
      </F>}
      <F label="Batch codes on packs (optional)" hint="Scan or type the code printed on the pack. Checked against the factory register when you sync.">
        <div className="row"><input value={code} disabled={locked} onChange={(e) => setCode(e.target.value)} placeholder="NG-12345-X" onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addCode(code); } }} />
          <button type="button" className="btn sm ghost" disabled={locked} onClick={() => addCode(code)}>Add</button>
          <button type="button" className="btn sm ghost" disabled={locked} onClick={() => scanInput.current?.click()}>Scan</button></div>
        <input ref={scanInput} type="file" accept="image/*" capture="environment" hidden onChange={onScanPhoto} />
        {d.scans.length > 0 && <div className="flagchips" style={{ marginTop: 8 }}>{d.scans.map((c: string) => <span key={c} className="tag code">{c}{!locked && <button type="button" className="linkbtn" style={{ marginLeft: 6 }} onClick={() => set("scans", d.scans.filter((x: string) => x !== c))} aria-label={`Remove ${c}`}>×</button>}</span>)}</div>}
      </F>
      <F label="Photo of the outlet (optional)" hint="The photo stays on this phone. Only its fingerprint is sent, to show it wasn't reused.">
        <input type="file" accept="image/*" capture="environment" disabled={locked} onChange={onPhoto} />
        {photo && <img src={photo} alt="Outlet" style={{ marginTop: 8, maxWidth: "100%", borderRadius: 4 }} />}
        {!photo && d.photo_hash && <span className="small muted">Photo fingerprint saved</span>}
      </F>
      <F label="Note"><textarea disabled={locked} value={d.note || ""} onChange={(e) => set("note", e.target.value)} /></F>
      {!locked ? <div className="stack" style={{ gap: 8 }}>
        <button className="btn primary bigbtn">Submit visit</button>
        <div className="row between">
          <button type="button" className="btn ghost" onClick={() => save(false)}>Save draft</button>
          {Object.keys(item.data).length > 0 && <button type="button" className="btn danger" onClick={async () => { await store.remove("captures", item.id); onDone(); }}>Delete draft</button>}
        </div>
      </div> : <p className="small muted">Submitted visits can't be edited. Ask your supervisor if something is wrong.</p>}
    </form>
  );
}
