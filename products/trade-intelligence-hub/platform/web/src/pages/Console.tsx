import React, { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ModuleGate, PageHead } from "../components/Shell";
import { BarList, Empty, ErrorNote, Field, Figures, LineChart, Loading, Modal, Panel, Status, Tabs, Tag, useAction, useApi, useToast } from "../components/ui";
import { ago, api, date, money, num, pct } from "../lib/api";
import { can, useSession } from "../lib/session";

const N = (v: number | null | undefined) => money(v, "NGN", true);           // amounts from the API are in kobo
const NM = (v: number | null | undefined) => money(v, "NGN", false);
const w = (role: string) => can(role, "analyst");
const FLAG_LABEL: Record<string, string> = {
  impossible_travel: "Impossible travel", away_from_outlet: "Away from outlet", off_territory: "Off territory", copied_location: "Copied location",
  reused_photo: "Reused photo", rapid_sequence: "Too quick", late_sync: "Synced late", weak_gps: "Weak GPS", outside_hours: "Outside hours", order_outlier: "Unusual order",
};
const CF_LABEL: Record<string, string> = { geo_conflict: "Same code, two places", unknown_code: "Never issued", expired: "Expired", diverted: "Wrong market", over_scanned: "Over-scanned", tampered: "Register changed" };

function Upload({ path, fields, label, onDone, accept = ".csv,.xlsx,.xls,.json" }: { path: string; fields?: Record<string, string>; label: string; onDone?: (r: any) => void; accept?: string }) {
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<any>(null);
  const { busy, run } = useAction();
  return (
    <form className="row" onSubmit={async (e) => {
      e.preventDefault(); if (!file) return;
      const fd = new FormData(); Object.entries(fields || {}).forEach(([k, v]) => fd.append(k, v)); fd.append("file", file);
      const r = await run(() => api.form(path, fd)); if (r) { setRes(r); onDone?.(r); }
    }}>
      <input type="file" accept={accept} onChange={(e) => setFile(e.target.files?.[0] || null)} style={{ maxWidth: 260 }} aria-label={label} />
      <button className="btn sm" disabled={!file || busy}>{busy ? "Loading…" : label}</button>
      {res && <span className={`small ${res.errors?.length ? "err" : "ok"}`}>{res.loaded ?? res.count ?? ""} loaded{res.errors?.length ? `, ${res.errors.length} rejected (row ${res.errors[0].row}: ${res.errors[0].error})` : ""}</span>}
    </form>
  );
}

// ================================================================== overview
export function Overview() {
  const { me } = useSession();
  const { data: o, loading, error } = useApi<any>("/api/c/overview");
  if (loading) return <Loading />;
  if (!o) return <ErrorNote error={error} />;
  const org = me!.org!;
  const empty = !o.agents && !o.products;
  const figs: { v: React.ReactNode; l: string; flag?: boolean }[] = [];
  if (o.field) figs.push({ v: num(o.field.agents_active), l: `agents active this week, ${num(o.field.synced_today)} records synced today` },
    { v: num(o.field.open_flags), l: "captures waiting for a supervisor", flag: o.field.open_flags > 0 });
  if (o.retailers) figs.push({ v: num(o.retailers.retailers), l: `outlets with a permanent ID, ${num(o.retailers.trusted)} trusted` });
  if (o.counterfeit) figs.push({ v: num(o.counterfeit.open), l: `counterfeit alerts open${o.counterfeit.median_detection_minutes != null ? `, ${o.counterfeit.median_detection_minutes} min to detect` : ""}`, flag: o.counterfeit.open > 0 });
  if (o.cash) figs.push({ v: pct(o.cash.auto_matched_share, 0), l: `of remittances matched automatically, ${N(o.cash.under_review_minor)} under review`, flag: o.cash.open_items > 0 });
  if (o.stockout) figs.push({ v: num(o.stockout.open), l: "shelves likely to run empty", flag: o.stockout.open > 0 });
  return (
    <div className="stack">
      <PageHead title={org.name} sub={`${num(o.agents)} agents, ${num(o.products)} products, ${num(o.regions)} territories`}
        actions={o.field && <a className="btn" href="/field" target="_blank" rel="noreferrer">Open the field app</a>} />
      {empty && <div className="note warn row between"><span>No data yet. Load a sample company or add your agents and products.</span><Link className="btn sm" to="/app/get-started">Get started</Link></div>}
      <Figures items={figs.slice(0, 5)} />
      <div className="cols">
        {o.field && <Panel title="Captures by territory, last 7 days" actions={<Link to="/app/field" className="small">Field sales</Link>}>
          {o.field.coverage.length ? <Coverage rows={o.field.coverage} /> : <Empty title="No captures yet" />}
        </Panel>}
        {o.field && <Panel title="Why captures were flagged, last 7 days">
          {o.field.flag_codes.length ? <BarList items={o.field.flag_codes.map(([k, n]: [string, number]) => ({ label: FLAG_LABEL[k] || k, value: n }))} color="var(--alert)" />
            : <Empty title="Nothing flagged this week" />}
        </Panel>}
      </div>
      <div className="cols">
        {o.mesh && <Panel title="Data mesh" actions={<Link to="/app/mesh" className="small">Query every brand</Link>}>
          <dl className="kv"><dt>Brands</dt><dd>{o.mesh.brands.join(", ") || "–"}</dd><dt>Data products</dt><dd>{o.mesh.products} ({o.mesh.certified} certified, {o.mesh.stale} stale)</dd>
            <dt>SKUs to map</dt><dd>{o.mesh.unmapped_skus}</dd></dl></Panel>}
        {o.emissions && <Panel title={`Scope 3, ${new Date().getFullYear()}`} actions={<Link to="/app/emissions" className="small">Footprint</Link>}>
          <div className="fig"><b style={{ fontSize: 28 }}>{num(o.emissions.total_tco2e, 0)} t CO₂e</b></div>
          <p className="small muted">Purchased goods and transport, from bills of materials and shipments.</p></Panel>}
        {o.promotions && <Panel title="Promotions" actions={<Link to="/app/promotions" className="small">Simulate</Link>}>
          <dl className="kv"><dt>Live now</dt><dd>{o.promotions.live}</dd><dt>Demand models</dt><dd>{o.promotions.models}</dd>
            <dt>Forecast accuracy</dt><dd>{o.promotions.forecast_accuracy != null ? `${o.promotions.forecast_accuracy}%` : "after the first finished promotion"}</dd></dl></Panel>}
      </div>
    </div>
  );
}

function Coverage({ rows }: { rows: { region: string; days: { day: string; n: number }[] }[] }) {
  const max = Math.max(1, ...rows.flatMap((r) => r.days.map((d) => d.n)));
  const days = rows[0]?.days.map((d) => d.day) || [];
  return (
    <div>
      <div className="heat" style={{ gridTemplateColumns: `130px repeat(${days.length}, 1fr)` }}>
        <span />{days.map((d) => <span key={d} className="small muted" style={{ textAlign: "center" }}>{new Date(d).toLocaleDateString(undefined, { weekday: "short" })}</span>)}
        {rows.map((r) => <React.Fragment key={r.region}>
          <span className="small" style={{ alignSelf: "center" }}>{r.region}</span>
          {r.days.map((d) => <span key={d.day} className="cell" title={`${r.region}, ${d.day}: ${d.n}`}
            style={{ background: d.n ? `color-mix(in srgb, var(--primary) ${Math.round(15 + 75 * d.n / max)}%, white)` : "var(--chalk)", color: d.n / max > 0.55 ? "#fff" : "var(--ink-2)" }}>{d.n || ""}</span>)}
        </React.Fragment>)}
      </div>
    </div>
  );
}

// ================================================================== master data
export function MasterData() {
  const { me } = useSession();
  const [tab, setTab] = useState<"agents" | "products" | "regions" | "stores">("agents");
  const regions = useApi<any[]>("/api/c/regions");
  const products = useApi<any[]>("/api/c/products");
  const stores = useApi<any[]>("/api/c/stores");
  const agents = useApi<any[]>(me!.org!.modules.includes("field") ? "/api/c/field/agents" : null);
  const admin = can(me!.role, "admin");
  const [a, setA] = useState({ code: "", name: "", phone: "", email: "", region_id: "" });
  const [r, setR] = useState({ code: "", name: "", lat: "", lon: "", radius_km: 60 });
  const { run } = useAction();
  const regName = Object.fromEntries((regions.data || []).map((x) => [x.id, x.name]));
  return (
    <div className="stack">
      <PageHead title="Agents, products and stores" sub="The shared master data every module uses: who captures, what you sell, where, and in which stores." />
      <Tabs tabs={[{ id: "agents", label: `Field agents (${agents.data?.length ?? 0})` }, { id: "products", label: `Products (${products.data?.length ?? 0})` },
        { id: "regions", label: `Territories (${regions.data?.length ?? 0})` }, { id: "stores", label: `Stores (${stores.data?.length ?? 0})` }]} value={tab} onChange={setTab} />
      {tab === "agents" && <Panel flush>
        {!agents.data ? <Loading /> : <div className="scroll"><table className="t">
          <thead><tr><th>Agent</th><th>Territory</th><th>Signs in as</th><th className="n">Captures, 30 d</th><th className="n">Flagged</th><th className="n">Order value</th><th>Last sync</th></tr></thead>
          <tbody>{agents.data.map((x) => <tr key={x.id}><td><b>{x.name}</b><div className="small muted code">{x.code}</div></td><td>{x.region}</td><td className="small">{x.email || <span className="muted">not linked</span>}</td>
            <td className="n">{x.captures_30d}</td><td className="n"><span className={`risk ${(x.flag_rate || 0) > 0.05 ? "hi" : ""}`}>{x.flagged_30d}</span></td><td className="n">{N(x.value_30d)}</td>
            <td className="small">{x.last_sync ? ago(x.last_sync) : "never"}</td></tr>)}</tbody></table></div>}
        {admin && <div className="pb stack">
          <form className="row" onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/c/agents", { ...a, region_id: a.region_id || null }), "Agent saved"); setA({ code: "", name: "", phone: "", email: "", region_id: "" }); agents.reload(); }}>
            <input required style={{ width: 90 }} placeholder="AG-021" value={a.code} onChange={(e) => setA({ ...a, code: e.target.value })} />
            <input required style={{ width: 170 }} placeholder="Name" value={a.name} onChange={(e) => setA({ ...a, name: e.target.value })} />
            <input style={{ width: 190 }} placeholder="Email they sign in with" value={a.email} onChange={(e) => setA({ ...a, email: e.target.value })} />
            <select style={{ width: 160 }} value={a.region_id} onChange={(e) => setA({ ...a, region_id: e.target.value })}><option value="">Territory</option>{(regions.data || []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>
            <button className="btn sm">Add agent</button>
          </form>
          <p className="small muted">Then invite the same email with the Field agent role under Team. Agents only ever see the field app. Or upload many at once:</p>
          <Upload path="/api/c/agents/upload" label="Upload agents" onDone={agents.reload} />
        </div>}
      </Panel>}
      {tab === "products" && <Panel flush>
        <div className="scroll"><table className="t"><thead><tr><th>SKU</th><th>Product</th><th>Brand</th><th>Pack</th><th className="n">List price</th><th className="n">Unit cost</th><th className="n">Weight</th></tr></thead>
          <tbody>{(products.data || []).map((p) => <tr key={p.id}><td className="code">{p.sku}</td><td>{p.name}</td><td>{p.brand}</td><td>{p.pack}</td><td className="n">{N(p.price_minor)}</td><td className="n">{N(p.cost_minor)}</td><td className="n">{p.weight_kg} kg</td></tr>)}</tbody></table></div>
        {admin && <div className="pb"><Upload path="/api/c/products/upload" label="Upload product master" onDone={products.reload} /></div>}
      </Panel>}
      {tab === "regions" && <Panel flush>
        <table className="t"><thead><tr><th>Code</th><th>Territory</th><th className="n">Centre</th><th className="n">Radius</th></tr></thead>
          <tbody>{(regions.data || []).map((x) => <tr key={x.id}><td className="code">{x.code}</td><td>{x.name}</td><td className="n small">{x.lat != null ? `${x.lat.toFixed(3)}, ${x.lon.toFixed(3)}` : "–"}</td><td className="n">{x.radius_km} km</td></tr>)}</tbody></table>
        {admin && <form className="pb row" onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/c/regions", { ...r, lat: r.lat === "" ? null : +r.lat, lon: r.lon === "" ? null : +r.lon }), "Territory saved"); regions.reload(); }}>
          <input required style={{ width: 80 }} placeholder="Code" value={r.code} onChange={(e) => setR({ ...r, code: e.target.value })} />
          <input required style={{ width: 160 }} placeholder="Name" value={r.name} onChange={(e) => setR({ ...r, name: e.target.value })} />
          <input style={{ width: 100 }} placeholder="Lat" value={r.lat} onChange={(e) => setR({ ...r, lat: e.target.value })} />
          <input style={{ width: 100 }} placeholder="Lon" value={r.lon} onChange={(e) => setR({ ...r, lon: e.target.value })} />
          <input type="number" style={{ width: 90 }} value={r.radius_km} onChange={(e) => setR({ ...r, radius_km: +e.target.value })} aria-label="Radius km" />
          <button className="btn sm">Save territory</button>
        </form>}
      </Panel>}
      {tab === "stores" && <Panel flush>
        {!stores.data?.length ? <Empty title="No stores yet">Stores come from your POS integration or the sample data.</Empty> :
          <table className="t"><thead><tr><th>Code</th><th>Store</th><th>Territory</th><th>Alert contact</th></tr></thead>
            <tbody>{stores.data.map((x) => <tr key={x.id}><td className="code">{x.code}</td><td>{x.name}</td><td>{x.region || regName[x.region_id] || ""}</td><td className="small">{x.alert_contact}</td></tr>)}</tbody></table>}
      </Panel>}
    </div>
  );
}

// ================================================================== F1 field
export function FieldPage() { return <ModuleGate id="field"><FieldSales /></ModuleGate>; }
function FieldSales() {
  const { me } = useSession();
  const [tab, setTab] = useState<"flagged" | "all" | "cleared" | "rejected">("flagged");
  const ov = useApi<any>("/api/c/field/overview");
  const feed = useApi<any[]>(`/api/c/field/captures?status=${tab === "all" ? "" : tab}`, [tab]);
  const [sel, setSel] = useState<any>(null);
  const [note, setNote] = useState("");
  const { run } = useAction();
  const o = ov.data;
  async function review(status: string) { await run(() => api.post(`/api/c/field/captures/${sel.id}/review`, { status, note }), status === "cleared" ? "Cleared" : "Rejected"); setSel(null); feed.reload(); ov.reload(); }
  return (
    <div className="stack">
      <PageHead title="Field sales" sub="Every visit, order and stock count from agents' phones, checked for signs it wasn't recorded where and when it says."
        actions={<a className="btn" href="/field" target="_blank" rel="noreferrer">Open the field app</a>} />
      {o && <Figures items={[{ v: num(o.agents_active), l: `of ${o.agents_total} agents active this week` }, { v: num(o.synced_today), l: "records synced today" },
        { v: num(o.devices_silent_24h), l: "phones silent for 24 h", flag: o.devices_silent_24h > 0 }, { v: num(o.open_flags), l: "captures waiting for review", flag: o.open_flags > 0 },
        { v: pct(o.flag_rate_7d, 1), l: "of this week's captures flagged" }]} />}
      <Tabs tabs={[{ id: "flagged", label: "To review" }, { id: "all", label: "All captures" }, { id: "cleared", label: "Cleared" }, { id: "rejected", label: "Rejected" }]} value={tab} onChange={setTab} />
      <Panel flush>{!feed.data ? <Loading /> : !feed.data.length ? <Empty title={tab === "flagged" ? "Nothing to review" : "No captures"} /> : <div className="scroll"><table className="t">
        <thead><tr><th className="n">Risk</th><th>Outlet</th><th>Agent</th><th>Recorded</th><th className="n">Order</th><th>Why</th><th>Status</th></tr></thead>
        <tbody>{feed.data.map((c) => <tr key={c.id} className="click" onClick={() => { setSel(c); setNote(""); }}>
          <td className="n"><span className={`risk ${c.risk >= 40 ? "hi" : ""}`}>{Math.round(c.risk)}</span></td>
          <td><b>{c.retailer_name || "–"}</b>{c.retailer_code && <div className="small muted code">{c.retailer_code}</div>}</td><td className="small">{c.agent}</td>
          <td className="small">{new Date(c.captured_at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}<div className="muted">synced {ago(c.received_at)}</div></td>
          <td className="n">{c.total_minor ? N(c.total_minor) : "–"}</td>
          <td><div className="flagchips">{(c.flags || []).map((f: any) => <Tag key={f.code} tone={f.weight >= 30 ? "red" : "yellow"}>{FLAG_LABEL[f.code] || f.code}</Tag>)}</div></td>
          <td><Status s={c.status} /></td></tr>)}</tbody></table></div>}</Panel>
      {sel && <Modal wide title={`${sel.retailer_name || "Capture"} · ${sel.agent}`} onClose={() => setSel(null)} footer={w(me!.role) && <>
        <button className="btn ghost" onClick={() => review("rejected")}>Reject capture</button>
        <button className="btn primary" onClick={() => review("cleared")}>Clear: it's genuine</button></>}>
        <div className="row" style={{ marginBottom: 10 }}><Tag tone={sel.risk >= 40 ? "red" : undefined}>risk {Math.round(sel.risk)}</Tag><Status s={sel.status} /><span className="small muted">recorded {new Date(sel.captured_at).toLocaleString()}, synced {ago(sel.received_at)}</span></div>
        {(sel.flags || []).length ? <ul>{sel.flags.map((f: any) => <li key={f.code}><b>{FLAG_LABEL[f.code] || f.code}.</b> {f.detail}</li>)}</ul> : <p className="muted">No checks failed.</p>}
        <table className="t calc"><tbody>
          <tr><td>Location</td><td>{sel.lat != null ? `${sel.lat.toFixed(5)}, ${sel.lon.toFixed(5)} (±${Math.round(sel.accuracy_m || 0)} m)` : "none"}</td></tr>
          <tr><td>Outlet ID</td><td className="code">{sel.retailer_code || "–"}</td></tr>
          <tr><td>Lines</td><td>{(sel.lines || []).map((l: any) => `${l.qty} x ${l.sku}`).join(", ") || "–"}</td></tr>
          <tr><td>Photo fingerprint</td><td className="code">{sel.photo_hash ? sel.photo_hash.slice(0, 16) + "…" : "none"}</td></tr>
          <tr><td>Device</td><td className="code">{sel.device_id}</td></tr></tbody></table>
        <Field label="Review note"><textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Called the outlet; the order was real." /></Field>
      </Modal>}
    </div>
  );
}

// ================================================================== F2 retailers
export function RetailersPage() { return <ModuleGate id="retailers"><Retailers /></ModuleGate>; }
function Retailers() {
  const { me } = useSession();
  const [tab, setTab] = useState<"list" | "review" | "load">("list");
  const st = useApi<any>("/api/c/retailers/stats");
  const [q, setQ] = useState("");
  const list = useApi<any[]>(`/api/c/retailers?q=${encodeURIComponent(q)}`, [q]);
  const rev = useApi<any[]>("/api/c/retailers/reviews");
  const [open, setOpen] = useState<string | null>(null);
  const { busy, run } = useAction();
  const s = st.data;
  return (
    <div className="stack">
      <PageHead title="Retailer identity" sub="Every kiosk, table and shop your agents and distributors know about, resolved into one permanent ID you can quote for credit and restocking."
        actions={w(me!.role) && <button className="btn primary" disabled={busy} onClick={() => run(() => api.post("/api/c/retailers/resolve"), "Re-clustered").then(() => { st.reload(); list.reload(); rev.reload(); })}>{busy ? "Resolving…" : "Re-run resolution"}</button>} />
      {s && <Figures items={[{ v: num(s.retailers), l: `outlets from ${num(s.records)} sightings` }, { v: pct(s.linked_share, 0), l: "of sightings linked to a permanent ID" },
        { v: num(s.multi_source), l: "confirmed by two or more sources" }, { v: num(s.trusted), l: "with trust 60 or more" }, { v: num(s.pending_reviews), l: "doubtful matches for a person", flag: s.pending_reviews > 0 }]} />}
      <Tabs tabs={[{ id: "list", label: "Outlets" }, { id: "review", label: `Review matches (${rev.data?.length ?? 0})` }, { id: "load", label: "Load a distributor list" }]} value={tab} onChange={setTab} />
      {tab === "list" && <div className="cols wide-left">
        <Panel flush title={<input placeholder="Search name, ID or area" style={{ width: 280 }} value={q} onChange={(e) => setQ(e.target.value)} />}>
          {!list.data ? <Loading /> : <div className="scroll" style={{ maxHeight: 640 }}><table className="t">
            <thead><tr><th>ID</th><th>Outlet</th><th>Type</th><th className="n">Sources</th><th className="n">Visits</th><th className="n">Trust</th></tr></thead>
            <tbody>{list.data.map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r.id)}><td className="code">{r.code}</td><td><b>{r.name}</b><div className="small muted">{r.area}{r.phone ? ` · ${r.phone}` : ""}</div></td>
              <td>{r.outlet_type}</td><td className="n">{r.sources}</td><td className="n">{r.visits}</td><td className="n"><b style={{ color: r.trust >= 60 ? "var(--good)" : r.trust < 30 ? "var(--alert)" : "inherit" }}>{Math.round(r.trust)}</b></td></tr>)}</tbody></table></div>}
        </Panel>
        {s && <Panel title="Trust scores"><BarList items={s.trust_bands.map((b: any) => ({ label: b.band, value: b.n }))} />
          <p className="small muted" style={{ marginTop: 12 }}>Trust adds up independent sources (25), repeat visits (25), one consistent phone number (15), a stable location (20) and time known (15).</p></Panel>}
      </div>}
      {tab === "review" && <Panel flush>{!rev.data?.length ? <Empty title="No doubtful matches" /> : <table className="t">
        <thead><tr><th className="n">Score</th><th>New sighting</th><th>Existing outlet</th><th>Evidence</th><th /></tr></thead>
        <tbody>{rev.data.map((m) => <tr key={m.id}><td className="n"><b>{Math.round(m.score * 100)}</b></td>
          <td><b>{m.record.name}</b><div className="small muted">{m.record.source} · {m.record.area} {m.record.phone}</div></td>
          <td><b>{m.retailer.name}</b><div className="small muted"><span className="code">{m.retailer.code}</span> · {m.retailer.sources} sources</div></td>
          <td className="small">name {Math.round(m.reasons.name * 100)}% · {m.reasons.distance_m != null ? `${m.reasons.distance_m} m apart` : "no location"} · phone {m.reasons.phone === 1 ? "same" : m.reasons.phone === 0 ? "different" : "missing"}</td>
          <td className="n">{w(me!.role) && <div className="row end">
            <button className="btn sm ghost" onClick={() => run(() => api.post(`/api/c/retailers/reviews/${m.id}`, { decision: "separate" }), "Kept separate").then(rev.reload)}>Different outlets</button>
            <button className="btn sm" onClick={() => run(() => api.post(`/api/c/retailers/reviews/${m.id}`, { decision: "merged" }), "Merged").then(() => { rev.reload(); list.reload(); st.reload(); })}>Same outlet</button></div>}</td></tr>)}</tbody></table>}</Panel>}
      {tab === "load" && <Panel title="Distributor or import list">
        <p className="muted">Columns: <code>ref, name, phone, lat, lon, area, type</code>. Each row becomes a sighting, matched to existing outlets or starting a new ID.</p>
        {w(me!.role) && <Upload path="/api/c/retailers/upload" fields={{ source: "distributor" }} label="Load list" onDone={() => { st.reload(); list.reload(); rev.reload(); }} />}
      </Panel>}
      {open && <RetailerModal id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function RetailerModal({ id, onClose }: { id: string; onClose: () => void }) {
  const { data } = useApi<any>(`/api/c/retailers/${id}`);
  if (!data) return <Modal title="Outlet" onClose={onClose}><Loading /></Modal>;
  return (
    <Modal wide title={`${data.name} · ${data.code}`} onClose={onClose}>
      <div className="row" style={{ marginBottom: 10 }}><Tag tone={data.trust >= 60 ? "green" : undefined}>trust {Math.round(data.trust)}</Tag><span className="small muted">{data.area} · {data.outlet_type} · known since {date(data.first_seen)} · {data.phone || "no phone"}</span></div>
      <dl className="kv" style={{ gridTemplateColumns: "200px 1fr", marginBottom: 12 }}>{Object.entries(data.trust_factors || {}).map(([k, v]) => <React.Fragment key={k}><dt>{k.replace(/_/g, " ")}</dt><dd>{String(v)}</dd></React.Fragment>)}</dl>
      <h3 style={{ margin: "8px 0" }}>Sightings ({data.records.length})</h3>
      <div className="scroll" style={{ maxHeight: 240 }}><table className="t"><tbody>{data.records.map((r: any) => <tr key={r.id}><td>{r.name}</td><td>{r.source}</td><td className="small">{r.phone}</td><td className="n small">{r.distance_m != null ? `${r.distance_m} m` : "–"}</td><td className="small">{date(r.seen_at)}</td></tr>)}</tbody></table></div>
      <p className="small muted" style={{ marginTop: 10 }}>Orders in the last 90 days: {N(data.order_value_90d)} across {data.captures.length} recent visits.</p>
    </Modal>
  );
}

// ================================================================== F3 counterfeit
export function CounterfeitPage() { return <ModuleGate id="counterfeit"><Counterfeit /></ModuleGate>; }
function Counterfeit() {
  const { me } = useSession();
  const [tab, setTab] = useState<"alerts" | "scans" | "register">("alerts");
  const st = useApi<any>("/api/c/counterfeit/stats");
  const [status, setStatus] = useState("open");
  const al = useApi<any[]>(`/api/c/counterfeit/alerts?status=${status}`, [status]);
  const [sel, setSel] = useState<any>(null);
  const [note, setNote] = useState("");
  const [code, setCode] = useState("");
  const [ver, setVer] = useState<any>(null);
  const [reg, setReg] = useState({ name: "", plant: "" });
  const { run } = useAction();
  const s = st.data;
  const slug = me!.org!.slug;
  async function act(st2: string) { await run(() => api.post(`/api/c/counterfeit/alerts/${sel.id}`, { status: st2, note }), "Updated"); setSel(null); al.reload(); st.reload(); }
  return (
    <div className="stack">
      <PageHead title="Counterfeit watch" sub="Batch codes sealed at the factory, checked against every scan in the market. One code in two cities inside an hour is a copy." />
      {s && <Figures items={[{ v: num(s.alerts_today), l: "alerts today", flag: s.alerts_today > 0 }, { v: num(s.open), l: "open or with a field rep" },
        { v: s.median_detection_minutes != null ? `${s.median_detection_minutes} min` : "–", l: "median scan-to-alert time" }, { v: pct(s.precision, 0), l: "of reviewed alerts confirmed fake" },
        { v: num(s.codes_registered), l: `codes registered, ${num(s.scans_today)} scans today` }]} />}
      <Tabs tabs={[{ id: "alerts", label: "Alerts" }, { id: "scans", label: "Scan map" }, { id: "register", label: "Registers and code check" }]} value={tab} onChange={setTab} />
      {tab === "alerts" && <Panel flush title={<div className="seg">{[["open", "Open"], ["confirmed_fake", "Confirmed fake"], ["false_alarm", "False alarm"], ["", "All"]].map(([k, l]) => <button key={k} aria-pressed={status === k} onClick={() => setStatus(k)}>{l}</button>)}</div>}>
        {!al.data ? <Loading /> : !al.data.length ? <Empty title="No alerts" /> : <div className="scroll"><table className="t">
          <thead><tr><th>Alert</th><th>Type</th><th>Code</th><th>Detected</th><th>Field rep</th><th>Status</th></tr></thead>
          <tbody>{al.data.map((a) => <tr key={a.id} className="click" onClick={() => { setSel(a); setNote(""); }}><td style={{ maxWidth: 420 }}><b>{a.title}</b></td>
            <td><Tag tone={a.severity >= 70 ? "red" : "yellow"}>{CF_LABEL[a.kind] || a.kind}</Tag></td><td className="code">{a.code}</td>
            <td className="small">{ago(a.detected_at)}<div className="muted">{Math.round(a.detection_seconds / 60)} min after the scan</div></td><td className="small">{a.agent || "–"}</td><td><Status s={a.status} /></td></tr>)}</tbody></table></div>}
      </Panel>}
      {tab === "scans" && s && <Panel title="Where codes were scanned, last 30 scans and open alerts"><ScanMap scans={s.recent_scans} alerts={(al.data || []).filter((a) => a.kind === "geo_conflict")} />
        <p className="small muted">Positions are plotted by latitude and longitude across Nigeria; lines join scans of the same code that can't both be genuine.</p></Panel>}
      {tab === "register" && <div className="cols">
        <Panel title="Check a code">
          <form className="row" onSubmit={async (e) => { e.preventDefault(); setVer(await api.get(`/api/c/counterfeit/verify/${encodeURIComponent(code)}`).catch((er) => ({ error: er.message }))); }}>
            <input placeholder="NG-12345-X" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} style={{ maxWidth: 200 }} /><button className="btn sm">Check</button></form>
          {ver && (ver.error ? <p className="err">{ver.error}</p> : <div style={{ marginTop: 12 }}>
            <div className="row"><Tag tone={ver.verdict === "genuine" ? "green" : "red"}>{ver.verdict}</Tag>{ver.issued && <span className="small muted">{ver.sku} · {ver.registry} · expires {date(ver.expires_at)}</span>}</div>
            {ver.issued && <p className="small" style={{ marginTop: 8 }}>Merkle proof: {ver.proof.length} steps from leaf <span className="code">{ver.leaf.slice(0, 12)}…</span> to sealed root <span className="code">{ver.merkle_root.slice(0, 12)}…</span>: {ver.proof_valid ? "valid" : "does not match"}.</p>}
          </div>)}
          <p className="small muted" style={{ marginTop: 14 }}>Shoppers can check packs themselves at <a href={`/verify/${slug}`} target="_blank" rel="noreferrer">{location.origin}/verify/{slug}</a>. Print it as a QR code on the pack.</p>
        </Panel>
        <Panel title="Sealed registers">
          <table className="t"><tbody>{(s?.registries || []).map((r: any) => <tr key={r.id}><td><b>{r.name}</b><div className="small muted">{r.plant} · sealed {date(r.sealed_at)} by {r.sealed_by}</div></td><td className="n">{num(r.count)} codes</td><td className="code small">{r.merkle_root.slice(0, 10)}…</td></tr>)}</tbody></table>
          {w(me!.role) && <div className="stack" style={{ marginTop: 12 }}>
            <div className="grid2"><Field label="Register name"><input value={reg.name} onChange={(e) => setReg({ ...reg, name: e.target.value })} placeholder="Agbara plant, March release" /></Field>
              <Field label="Plant"><input value={reg.plant} onChange={(e) => setReg({ ...reg, plant: e.target.value })} /></Field></div>
            <p className="small muted">File columns: <code>code, sku, produced_at, expires_at, units, region</code>. The register is sealed when it's created: new codes need a new register.</p>
            {reg.name && <Upload path="/api/c/counterfeit/registries" fields={reg} label="Seal register" onDone={() => st.reload()} />}
          </div>}
        </Panel>
      </div>}
      {sel && <Modal wide title={sel.title} onClose={() => setSel(null)} footer={w(me!.role) && <>
        <button className="btn ghost" onClick={() => act("false_alarm")}>False alarm</button>
        <button className="btn ghost" onClick={() => act("dispatched")}>Field rep dispatched</button>
        <button className="btn primary" onClick={() => act("confirmed_fake")}>Confirmed fake</button></>}>
        <div className="row" style={{ marginBottom: 10 }}><Tag tone="red">{CF_LABEL[sel.kind]}</Tag><span className="code">{sel.code}</span><Status s={sel.status} /><span className="small muted">detected {ago(sel.detected_at)}{sel.agent ? ` · nearest rep ${sel.agent}` : ""}</span></div>
        <dl className="kv">{Object.entries(sel.detail || {}).filter(([k]) => k !== "points").map(([k, v]) => <React.Fragment key={k}><dt>{k.replace(/_/g, " ")}</dt><dd>{Array.isArray(v) ? v.join(" and ") : String(v)}</dd></React.Fragment>)}</dl>
        {sel.note && <p className="small" style={{ whiteSpace: "pre-wrap" }}>{sel.note}</p>}
        <Field label="Note"><textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="What the field rep found" /></Field>
      </Modal>}
    </div>
  );
}

function ScanMap({ scans, alerts }: { scans: any[]; alerts: any[] }) {
  const W = 640, H = 460, lon0 = 2.6, lon1 = 14.7, lat0 = 4.2, lat1 = 13.9;
  const X = (lon: number) => ((lon - lon0) / (lon1 - lon0)) * W;
  const Y = (lat: number) => H - ((lat - lat0) / (lat1 - lat0)) * H;
  const cities: [string, number, number][] = [["Lagos", 6.52, 3.38], ["Ibadan", 7.38, 3.93], ["Abuja", 9.06, 7.49], ["Kano", 12.0, 8.52], ["Port Harcourt", 4.82, 7.03], ["Onitsha", 6.14, 6.79]];
  return (
    <div className="mapbox"><svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto", display: "block" }} role="img" aria-label="Scan locations across Nigeria">
      {cities.map(([n, la, lo]) => <g key={n}><circle cx={X(lo)} cy={Y(la)} r="3" fill="var(--faint)" /><text x={X(lo) + 7} y={Y(la) + 4} style={{ font: "500 12px var(--font)", fill: "var(--muted)" }}>{n}</text></g>)}
      {scans.filter((s) => s.lat != null).map((s) => <circle key={s.id} cx={X(s.lon)} cy={Y(s.lat)} r="4.5" fill={s.verdict === "genuine" ? "var(--primary)" : "var(--alert)"} opacity="0.7"><title>{s.code} · {s.place} · {s.verdict}</title></circle>)}
      {alerts.filter((a) => a.detail?.points).map((a) => { const [p, q] = a.detail.points; return <g key={a.id}>
        <line x1={X(p[1])} y1={Y(p[0])} x2={X(q[1])} y2={Y(q[0])} stroke="var(--alert)" strokeWidth="2" strokeDasharray="5 4" />
        <circle cx={X(p[1])} cy={Y(p[0])} r="7" fill="none" stroke="var(--alert)" strokeWidth="2" /><circle cx={X(q[1])} cy={Y(q[0])} r="7" fill="none" stroke="var(--alert)" strokeWidth="2" />
        <text x={(X(p[1]) + X(q[1])) / 2 + 8} y={(Y(p[0]) + Y(q[0])) / 2} style={{ font: "600 12px var(--font)", fill: "var(--alert)" }}>{a.code}: {a.detail.distance_km} km in {a.detail.minutes} min</text></g>; })}
    </svg></div>
  );
}

// ================================================================== F4 cash
export function CashPage() { return <ModuleGate id="cash"><Cash /></ModuleGate>; }
function Cash() {
  const { me } = useSession();
  const [tab, setTab] = useState<"exceptions" | "ledger" | "pickups" | "connect">("exceptions");
  const sum = useApi<any>("/api/c/cash/summary");
  const exc = useApi<any[]>("/api/c/cash/exceptions");
  const led = useApi<any[]>(tab === "ledger" ? "/api/c/cash/ledger" : null, [tab]);
  const pick = useApi<any[]>(tab === "pickups" ? "/api/c/cash/pickups" : null, [tab]);
  const integ = useApi<any[]>(tab === "connect" ? "/api/c/cash/integrations" : null, [tab]);
  const [sel, setSel] = useState<any>(null);
  const [note, setNote] = useState("");
  const [secret, setSecret] = useState<any>(null);
  const { busy, run } = useAction();
  const s = sum.data;
  const reload = () => { sum.reload(); exc.reload(); led.reload(); };
  return (
    <div className="stack">
      <PageHead title="Cash reconciliation" sub="Agents' cash declarations matched to Paga, OPay and bank receipts, every 15 minutes. Shortfalls surface the same day, not after two weeks."
        actions={w(me!.role) && <button className="btn primary" disabled={busy} onClick={() => run(() => api.post("/api/c/cash/reconcile"), "Reconciled").then(reload)}>{busy ? "Matching…" : "Reconcile now"}</button>} />
      {s && <Figures items={[{ v: N(s.declared_minor), l: "declared by agents, last 7 days" }, { v: N(s.received_minor), l: "received through Paga, OPay and bank" },
        { v: pct(s.auto_matched_share, 0), l: "matched automatically" }, { v: s.median_hours_to_settle != null ? `${s.median_hours_to_settle} h` : "–", l: `median declaration-to-receipt, ${pct(s.within_window_share, 0)} inside the window` },
        { v: N(s.under_review_minor), l: `in ${s.open_items} exceptions to resolve`, flag: s.open_items > 0 }]} />}
      <Tabs tabs={[{ id: "exceptions", label: `Exceptions (${exc.data?.length ?? 0})` }, { id: "ledger", label: "Ledger" }, { id: "pickups", label: "Cash pickups" }, { id: "connect", label: "Connect Paga, OPay, bank" }]} value={tab} onChange={setTab} />
      {tab === "exceptions" && <Panel flush>{!exc.data?.length ? <Empty title="Every remittance is accounted for" /> : <table className="t">
        <thead><tr><th>Agent</th><th>Issue</th><th className="n">Declared</th><th className="n">Received</th><th className="n">Difference</th><th>Raised</th></tr></thead>
        <tbody>{exc.data.map((m) => <tr key={m.id} className="click" onClick={() => { setSel(m); setNote(""); }}><td>{m.agent}</td><td><Tag tone={m.status === "unexpected_receipt" ? "blue" : "red"}>{m.status.replace(/_/g, " ")}</Tag><div className="small muted">{m.reason}</div></td>
          <td className="n">{m.declared_minor ? N(m.declared_minor) : "–"}</td><td className="n">{m.received_minor ? N(m.received_minor) : "–"}</td>
          <td className="n"><b style={{ color: m.variance_minor < 0 ? "var(--alert)" : "inherit" }}>{m.variance_minor > 0 ? "+" : ""}{N(m.variance_minor)}</b></td><td className="small">{ago(m.created_at)}</td></tr>)}</tbody></table>}</Panel>}
      {tab === "ledger" && <Panel flush>{!led.data ? <Loading /> : <div className="scroll" style={{ maxHeight: 640 }}><table className="t">
        <thead><tr><th>Declared</th><th>Agent</th><th>Channel</th><th className="n">Amount</th><th className="n">Received</th><th>Matched by</th><th>Status</th></tr></thead>
        <tbody>{led.data.map((d) => <tr key={d.id}><td className="small">{new Date(d.declared_at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
          <td>{d.agent}<div className="small muted code">{d.agent_code}</div></td><td>{d.channel}</td><td className="n">{N(d.amount_minor)}</td><td className="n">{d.received_minor != null ? N(d.received_minor) : "–"}</td>
          <td className="small">{d.method || "–"}<div className="muted code">{(d.refs || []).join(", ")}</div></td><td><Status s={d.match_status || d.status} /></td></tr>)}</tbody></table></div>}</Panel>}
      {tab === "pickups" && <Panel flush>{!pick.data ? <Loading /> : !pick.data.length ? <Empty title="No agent needs a pickup">Agents holding more than the pickup threshold, or about to within a day, appear here.</Empty> : <table className="t">
        <thead><tr><th>Agent</th><th className="n">Cash on hand (est.)</th><th className="n">Collects per day</th><th>Pick up by</th></tr></thead>
        <tbody>{pick.data.map((p) => <tr key={p.agent_id}><td><b>{p.agent}</b> <span className="small muted code">{p.code}</span></td><td className="n">{N(p.on_hand_minor)}</td><td className="n">{N(p.daily_collection_minor)}</td>
          <td>{p.urgent ? <Tag tone="red">today</Tag> : date(p.pickup_by)}</td></tr>)}</tbody></table>}
        <p className="pb small muted">Cash on hand = orders recorded in the field over the last 14 days minus what was remitted or picked up.</p></Panel>}
      {tab === "connect" && <Panel title="Payment webhooks">
        <p className="small muted">Point each provider's webhook at the URL below and paste the secret into its dashboard. Requests must carry <code>X-Signature</code>: the hex HMAC-SHA512 of the raw body with that secret. Retried webhooks are stored once.</p>
        {!integ.data ? <Loading /> : <table className="t"><tbody>{integ.data.map((i) => <tr key={i.provider}><td><b>{i.provider}</b></td><td className="small"><code>{i.webhook_url}</code></td>
          <td>{i.secret_set ? <Tag tone="green">secret set</Tag> : <Tag tone="yellow">no secret</Tag>}</td>
          <td className="n">{can(me!.role, "admin") && <button className="btn sm ghost" onClick={async () => { const r = await run(() => api.post(`/api/c/cash/integrations/${i.provider}/secret`)); if (r) { setSecret(r); integ.reload(); } }}>{i.secret_set ? "Rotate secret" : "Create secret"}</button>}</td></tr>)}</tbody></table>}
        {secret && <div className="note warn" style={{ marginTop: 12 }}>New {secret.provider} secret, shown once: <code style={{ wordBreak: "break-all" }}>{secret.secret}</code></div>}
        <h3 className="group-label" style={{ marginTop: 18 }}>Or load a statement</h3>
        <p className="small muted">Columns: <code>reference, amount, account, received_at, narration</code> (amount in naira). Agents are found by wallet number or their code in the narration.</p>
        <Upload path="/api/c/cash/events/upload" fields={{ provider: "bank" }} label="Load bank statement" onDone={reload} />
      </Panel>}
      {sel && <Modal title={`${sel.agent}: ${sel.status.replace(/_/g, " ")}`} onClose={() => setSel(null)} footer={w(me!.role) && <>
        <button className="btn ghost" onClick={async () => { await run(() => api.post(`/api/c/cash/exceptions/${sel.id}/resolve`, { resolution: "written_off", note }), "Written off"); setSel(null); reload(); }}>Write off</button>
        <button className="btn ghost" onClick={async () => { await run(() => api.post(`/api/c/cash/exceptions/${sel.id}/resolve`, { resolution: "accepted", note }), "Accepted"); setSel(null); reload(); }}>Accept as is</button>
        <button className="btn primary" onClick={async () => { await run(() => api.post(`/api/c/cash/exceptions/${sel.id}/resolve`, { resolution: "recovered", note }), "Marked recovered"); setSel(null); reload(); }}>Recovered</button></>}>
        <p>{sel.reason}</p>
        <dl className="kv"><dt>Declared</dt><dd>{N(sel.declared_minor)}</dd><dt>Received</dt><dd>{N(sel.received_minor)}</dd><dt>Difference</dt><dd>{N(sel.variance_minor)}</dd><dt>Raised</dt><dd>{new Date(sel.created_at).toLocaleString()}</dd></dl>
        <Field label="Note (kept in the audit log)"><textarea value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </Modal>}
    </div>
  );
}

// ================================================================== F5 mesh
export function MeshPage() { return <ModuleGate id="mesh"><Mesh /></ModuleGate>; }
const METRICS = [["revenue", "Revenue"], ["units", "Units"], ["cost", "Cost"], ["margin", "Gross margin"], ["margin_pct", "Margin %"], ["stock_cover_days", "Days of stock"]];
const DIMS = [["brand", "Brand"], ["market", "Market"], ["sku", "Product"], ["warehouse", "Warehouse"], ["month", "Month"]];
function Mesh() {
  const { me } = useSession();
  const [tab, setTab] = useState<"query" | "catalogue" | "skus">("query");
  const st = useApi<any>("/api/c/mesh/stats");
  const cat = useApi<any[]>("/api/c/mesh/catalogue");
  const skus = useApi<any[]>(tab === "skus" ? "/api/c/mesh/skus" : null, [tab]);
  const prods = useApi<any[]>("/api/c/products");
  const [qb, setQb] = useState({ metrics: ["revenue", "margin_pct"], group_by: ["brand"], days: 90, certified_only: false });
  const [res, setRes] = useState<any>(null);
  const [saved, setSaved] = useState("top_skus");
  const { busy, run } = useAction();
  const s = st.data;
  const toggle = (k: "metrics" | "group_by", v: string) => setQb({ ...qb, [k]: qb[k].includes(v) ? qb[k].filter((x) => x !== v) : [...qb[k], v] });
  async function go() { setRes(await run(() => api.post("/api/c/mesh/query", { metrics: qb.metrics, group_by: qb.group_by, filters: qb.days ? { days: qb.days } : {}, certified_only: qb.certified_only }))); }
  async function goSaved(k: string) { setSaved(k); setRes(await run(() => api.get(`/api/c/mesh/saved/${k}?certified_only=${qb.certified_only}`))); }
  useEffect(() => { goSaved("top_skus"); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  const fmt = (c: string, v: any) => v == null ? "–" : c === "revenue" || c === "cost" || c === "margin" ? NM(v) : c === "margin_pct" ? pct(v, 1) : c === "stock_cover_days" ? `${num(v, 1)} d` : c === "units" ? num(v) : v;
  return (
    <div className="stack">
      <PageHead title="Data mesh" sub="Each brand owns and certifies its own data products. One product master maps every local SKU, so one query covers every brand, market and currency." />
      {s && <Figures items={[{ v: s.brands.length, l: s.brands.join(", ") || "brands" }, { v: `${s.certified} of ${s.products}`, l: "data products certified" },
        { v: num(s.rows), l: "harmonised rows" }, { v: num(s.unmapped_skus), l: "local SKUs not yet mapped", flag: s.unmapped_skus > 0 }]} />}
      <Tabs tabs={[{ id: "query", label: "Query" }, { id: "catalogue", label: "Catalogue" }, { id: "skus", label: "SKU mapping" }]} value={tab} onChange={setTab} />
      {tab === "query" && <>
        <Panel title="Ask across every brand">
          <div className="row" style={{ marginBottom: 12 }}>{[["top_skus", "Top SKUs, 30 days"], ["margin_by_brand", "Margin by brand and market"], ["stock_cover", "Lowest stock cover"], ["monthly_trend", "Revenue by month"]].map(([k, l]) =>
            <button key={k} className="chip" aria-pressed={saved === k && res?.key === k} onClick={() => goSaved(k)}>{l}</button>)}</div>
          <div className="qb">
            <Field label="Show"><div className="chips">{METRICS.map(([k, l]) => <button type="button" key={k} className="chip" aria-pressed={qb.metrics.includes(k)} onClick={() => toggle("metrics", k)}>{l}</button>)}</div></Field>
            <Field label="By"><div className="chips">{DIMS.map(([k, l]) => <button type="button" key={k} className="chip" aria-pressed={qb.group_by.includes(k)} onClick={() => toggle("group_by", k)}>{l}</button>)}</div></Field>
            <Field label="Period"><select value={qb.days} onChange={(e) => setQb({ ...qb, days: +e.target.value })}>{[[30, "Last 30 days"], [90, "Last 90 days"], [365, "Last 12 months"], [0, "All time"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
            <div><label className="check" style={{ marginBottom: 10 }}><input type="checkbox" checked={qb.certified_only} onChange={(e) => setQb({ ...qb, certified_only: e.target.checked })} />Certified data only</label>
              <button className="btn primary" disabled={busy} onClick={() => { setSaved(""); go(); }}>Run query</button></div>
          </div>
        </Panel>
        {res && <Panel flush title={res.title || "Result"} actions={<span className="small muted">{num(res.facts)} rows scanned in {res.ms} ms</span>}>
          {!res.rows.length ? <Empty title="No data for that question" /> : <div className="scroll"><table className="t">
            <thead><tr>{res.columns.map((c: string) => <th key={c} className={METRICS.some(([k]) => k === c) ? "n" : ""}>{(METRICS.find(([k]) => k === c) || DIMS.find(([k]) => k === c) || [c, c])[1]}</th>)}</tr></thead>
            <tbody>{res.rows.map((r: any, i: number) => <tr key={i}>{res.columns.map((c: string) => <td key={c} className={METRICS.some(([k]) => k === c) ? "n" : ""}>
              {c === "sku" ? <><b>{r.product}</b>{String(r.sku).startsWith("unmapped:") ? <div className="small err">{r.sku.replace("unmapped:", "not mapped: ")}</div> : <div className="small muted code">{r.sku}</div>}</> : fmt(c, r[c])}</td>)}</tr>)}</tbody></table></div>}
        </Panel>}
      </>}
      {tab === "catalogue" && <div className="stack">{(cat.data || []).map((d) => (
        <Panel key={d.id} title={<div><h3>{d.name}</h3><span className="small muted">{d.brand} · {d.source_system} · {d.currency} · owner {d.owner}</span></div>} flush>
          <table className="t"><thead><tr><th>Data product</th><th>Kind</th><th className="n">Rows</th><th>Loaded</th><th>Quality</th><th>Certified</th><th /></tr></thead>
            <tbody>{d.products.map((p: any) => <tr key={p.id}><td><b>{p.title}</b><div className="small muted code">{p.slug}</div></td><td>{p.kind}</td><td className="n">{num(p.rows)}</td>
              <td>{p.last_loaded_at ? <span style={{ color: p.fresh ? "inherit" : "var(--alert)" }}>{ago(p.last_loaded_at)}</span> : <Tag tone="yellow">never</Tag>}<div className="small muted">SLA {p.freshness_sla_hours} h</div></td>
              <td className="small">{p.quality?.completeness != null ? `${pct(p.quality.completeness, 0)} complete, ${p.quality.unmapped_skus} unmapped` : "–"}</td>
              <td>{p.certified ? <Tag tone="green">certified</Tag> : <span className="muted small">no</span>}</td>
              <td className="n">{w(me!.role) && <div className="row end">
                <Upload path={`/api/c/mesh/products/${p.id}/load`} label="Load" onDone={() => { cat.reload(); st.reload(); }} />
                {!p.certified && can(me!.role, "admin") && <button className="btn sm ghost" onClick={() => run(() => api.post(`/api/c/mesh/products/${p.id}/certify`), "Certified").then(() => { cat.reload(); st.reload(); })}>Certify</button>}</div>}</td></tr>)}</tbody></table>
        </Panel>))}</div>}
      {tab === "skus" && <Panel flush>{!skus.data ? <Loading /> : <table className="t">
        <thead><tr><th>Brand</th><th>Local SKU</th><th>Local name</th><th>Maps to</th><th className="n">Confidence</th><th>How</th></tr></thead>
        <tbody>{skus.data.map((m) => <tr key={m.id}><td className="small">{m.brand}</td><td className="code">{m.sku_local}</td><td>{m.name_local}</td>
          <td>{w(me!.role) ? <select value={m.sku_global} onChange={(e) => run(() => api.patch(`/api/c/mesh/skus/${m.id}`, { sku_global: e.target.value }), "Mapping saved").then(skus.reload)} style={{ maxWidth: 260 }}>
            <option value="">Not mapped</option>{(prods.data || []).map((p) => <option key={p.sku} value={p.sku}>{p.name}</option>)}</select> : m.sku_global || "–"}</td>
          <td className="n">{Math.round(m.confidence * 100)}%</td><td>{m.method === "unmapped" ? <Tag tone="yellow">needs a person</Tag> : m.method}</td></tr>)}</tbody></table>}</Panel>}
    </div>
  );
}

// ================================================================== F6 promotions
export function PromotionsPage() { return <ModuleGate id="promotions"><Promotions /></ModuleGate>; }
function Promotions() {
  const { me } = useSession();
  const { data, reload } = useApi<any>("/api/c/promotions");
  const regions = useApi<any[]>("/api/c/regions");
  const [pick, setPick] = useState<{ sku: string; region_id: string } | null>(null);
  const [depth, setDepth] = useState(0.15);
  const [days, setDays] = useState(7);
  const [sim, setSim] = useState<any>(null);
  const [err, setErr] = useState("");
  const { busy, run } = useAction();
  useEffect(() => { if (data?.models?.length && !pick) { const m = data.models.find((x: any) => x.sku === "CW-DET-900") || data.models[0]; setPick({ sku: m.sku, region_id: m.region_id }); } }, [data, pick]);
  useEffect(() => {
    if (!pick) return;
    const t = setTimeout(() => api.post("/api/c/promotions/simulate", { ...pick, depth, days }).then((r) => { setSim(r); setErr(""); }).catch((e) => setErr(e.message)), 120);
    return () => clearTimeout(t);
  }, [pick, depth, days]);
  if (!data) return <Loading />;
  const skus = Array.from(new Map(data.models.map((m: any) => [m.sku, m.product])).entries()) as [string, string][];
  const regs = (regions.data || []).filter((r) => data.models.some((m: any) => m.region_id === r.id));
  return (
    <div className="stack">
      <PageHead title="Promotion engine" sub="Demand models per product and territory, from daily store sales, price, competitor price and weather. Simulate a discount before you fund it."
        actions={w(me!.role) && <button className="btn" disabled={busy} onClick={() => run(() => api.post("/api/c/promotions/train"), "Models retrained").then(reload)}>{busy ? "Training…" : "Retrain models"}</button>} />
      <Figures items={[{ v: num(data.models.length), l: `demand models (v${data.model_version ?? "–"})` }, { v: data.metrics?.median_mape != null ? pct(1 - data.metrics.median_mape, 0) : "–", l: "typical daily accuracy on held-out days" },
        { v: data.forecast_accuracy != null ? `${data.forecast_accuracy}%` : "–", l: "accuracy on finished promotions" }, { v: N(data.margin_from_promos_minor), l: "forecast extra margin, live and finished" }]} />
      <div className="cols wide-left">
        <Panel title="Simulate a promotion">
          {!pick ? <Empty title="No models yet">Load daily store sales, then retrain.</Empty> : <>
            <div className="grid3">
              <Field label="Product"><select value={pick.sku} onChange={(e) => setPick({ ...pick, sku: e.target.value })}>{skus.map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select></Field>
              <Field label="Territory"><select value={pick.region_id} onChange={(e) => setPick({ ...pick, region_id: e.target.value })}>{regs.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></Field>
              <Field label="Days"><input type="number" min={1} max={60} value={days} onChange={(e) => setDays(Math.max(1, Math.min(60, +e.target.value || 1)))} /></Field>
            </div>
            <Field label={`Discount: ${Math.round(depth * 100)}%`}><input type="range" min={0} max={0.4} step={0.05} value={depth} onChange={(e) => setDepth(+e.target.value)} style={{ width: "100%" }} /></Field>
            {err && <p className="err">{err}</p>}
            {sim && <>
              <Figures items={[{ v: `${sim.uplift_pct > 0 ? "+" : ""}${sim.uplift_pct}%`, l: `units (${num(sim.baseline.units)} to ${num(sim.promo.units)})` },
                { v: N(sim.promo.revenue_minor - sim.baseline.revenue_minor), l: "extra revenue" }, { v: N(sim.incremental_margin_minor), l: "extra gross margin", flag: sim.incremental_margin_minor < 0 },
                { v: `${Math.round(sim.recommended_depth * 100)}%`, l: `best depth for margin (${N(sim.recommended_margin_minor)})` }]} />
              <LineChart height={200} yFmt={(v) => money(v / 100)} series={[{ name: "Extra gross margin", color: "var(--primary)", points: sim.curve.map((c: any) => ({ x: `${Math.round(c.depth * 100)}%`, y: c.margin_minor - sim.baseline.margin_minor })) }]} />
              <p className="small muted">Elasticity {sim.model.elasticity} (a 10% price cut lifts units about {Math.round(((0.9 ** sim.model.elasticity) - 1) * 100)}%), extra promotion lift {sim.model.promo_lift}, fitted on {num(sim.model.n)} store-days; answered in {sim.ms} ms.</p>
              {w(me!.role) && <button className="btn primary" onClick={async () => {
                const start = new Date(); start.setDate(start.getDate() + 3); const end = new Date(start); end.setDate(end.getDate() + days - 1);
                await run(() => api.post("/api/c/promotions", { ...pick, depth: Math.max(0.05, depth), starts: start.toISOString().slice(0, 10), ends: end.toISOString().slice(0, 10) }), "Promotion planned"); reload();
              }}>Plan this promotion from {new Date(Date.now() + 3 * 864e5).toLocaleDateString(undefined, { day: "numeric", month: "short" })}</button>}
            </>}
          </>}
        </Panel>
        <Panel title="Price sensitivity" flush><div className="scroll" style={{ maxHeight: 520 }}><table className="t">
          <thead><tr><th>Product</th><th>Territory</th><th className="n">Elasticity</th><th className="n">Error</th></tr></thead>
          <tbody>{data.models.map((m: any) => <tr key={`${m.sku}|${m.region_id}`} className="click" onClick={() => setPick({ sku: m.sku, region_id: m.region_id })}><td className="small">{m.product}</td><td className="small">{m.region}</td>
            <td className="n">{m.elasticity}</td><td className="n small">{m.mape != null ? pct(m.mape, 0) : "–"}</td></tr>)}</tbody></table></div></Panel>
      </div>
      <Panel title="Promotions" flush>{!data.promotions.length ? <Empty title="No promotions yet" /> : <table className="t">
        <thead><tr><th>Promotion</th><th>Territory</th><th>Dates</th><th className="n">Forecast uplift</th><th className="n">Actual uplift</th><th className="n">Forecast error</th><th>Status</th></tr></thead>
        <tbody>{data.promotions.map((p: any) => <tr key={p.id}><td><b>{p.name}</b></td><td>{p.region}</td><td className="small">{date(p.starts)} to {date(p.ends)}</td>
          <td className="n">{p.forecast?.uplift_pct != null ? `+${p.forecast.uplift_pct}%` : "–"}</td><td className="n">{p.actual?.uplift_pct != null ? `${p.actual.uplift_pct > 0 ? "+" : ""}${p.actual.uplift_pct}%` : "–"}</td>
          <td className="n">{p.actual?.forecast_error_pct != null ? `${p.actual.forecast_error_pct > 0 ? "+" : ""}${p.actual.forecast_error_pct}%` : "–"}</td><td><Status s={p.status} /></td></tr>)}</tbody></table>}</Panel>
    </div>
  );
}

// ================================================================== F7 emissions
export function EmissionsPage() { return <ModuleGate id="emissions"><Emissions /></ModuleGate>; }
function Emissions() {
  const { me } = useSession();
  const [year, setYear] = useState(new Date().getFullYear());
  const fp = useApi<any>(`/api/c/emissions/footprint?year=${year}`, [year]);
  const ships = useApi<any[]>("/api/c/emissions/shipments");
  const [sel, setSel] = useState<string | null>(null);
  const [fac, setFac] = useState<any>(null);
  const { run } = useAction();
  const f = fp.data;
  useEffect(() => { if (f && !fac) setFac({ ...f.factors.factors, source: f.factors.custom ? f.factors.source : "" }); }, [f, fac]);
  if (!f) return <Loading />;
  const dq = f.data_quality || {};
  return (
    <div className="stack">
      <PageHead title="Scope 3 emissions" sub="Purchased goods from bills of materials, transport from bills of lading and GPS routes. Every number traces back to its shipment and factor."
        actions={<><select value={year} onChange={(e) => setYear(+e.target.value)} style={{ width: 100 }} aria-label="Year">{[0, 1, 2].map((k) => <option key={k}>{new Date().getFullYear() - k}</option>)}</select>
          <a className="btn" href={`/api/c/emissions/report.csv?year=${year}`}>Download report (CSV)</a></>} />
      {!f.factors.custom && <div className="note warn">The emission factors in use are indicative defaults. Replace them with your reporting year's GLEC, DEFRA or carrier values below before you publish anything.</div>}
      <Figures items={[{ v: `${num(f.total_tco2e, 0)} t`, l: `CO₂e in ${f.year} across categories 1, 4 and 9` }, ...f.categories.map((c: any) => ({ v: `${num(c.tco2e, 1)} t`, l: `Cat ${c.category}: ${c.name}` })),
        { v: pct(dq.gps, 0), l: "of tonne-km from GPS tracks" }]} />
      <div className="cols wide-left">
        <Panel title="Footprint per product" flush><div className="scroll"><table className="t">
          <thead><tr><th>Product</th><th className="n">Units shipped</th><th className="n">Materials / unit</th><th className="n">Transport / unit</th><th className="n">Total / unit</th><th className="n">Primary data</th></tr></thead>
          <tbody>{f.skus.map((x: any) => <tr key={x.sku}><td>{x.product}</td><td className="n">{num(x.units_shipped)}</td><td className="n">{num(x.materials_kg_per_unit, 3)} kg</td>
            <td className="n">{x.transport_kg_per_unit != null ? `${num(x.transport_kg_per_unit, 3)} kg` : "–"}</td><td className="n"><b>{num(x.total_kg_per_unit, 3)} kg</b></td><td className="n">{pct(x.primary_material_share, 0)}</td></tr>)}</tbody></table></div></Panel>
        <Panel title="Transport data quality"><BarList items={Object.entries(dq).map(([k, v]) => ({ label: { gps: "GPS track", declared: "Carrier's declared km", estimated: "Estimated (straight line x detour)", missing: "Missing" }[k] || k, value: Math.round((v as number) * 1000) / 10 }))} fmt={(v) => `${v}%`} />
          {fac && can(me!.role, "admin") && <form style={{ marginTop: 16 }} onSubmit={async (e) => { e.preventDefault(); const { source, ...rest } = fac;
            await run(() => api.post("/api/c/emissions/factors", { factors: Object.fromEntries(Object.entries(rest).map(([k, v]) => [k, +(v as any)])), source }), "Factors saved and every shipment recalculated"); fp.reload(); ships.reload(); }}>
            <h3 className="group-label">Mode factors (kg CO₂e per tonne-km)</h3>
            <div className="grid2">{["road", "rail", "sea", "air"].map((k) => <Field key={k} label={k}><input type="number" step="0.001" min="0" value={fac[k]} onChange={(e) => setFac({ ...fac, [k]: e.target.value })} /></Field>)}</div>
            <Field label="Source" hint="e.g. GLEC Framework v3, DEFRA 2026, carrier data"><input required minLength={3} value={fac.source} onChange={(e) => setFac({ ...fac, source: e.target.value })} /></Field>
            <button className="btn sm">Save and recalculate</button>
          </form>}
        </Panel>
      </div>
      <Panel title="Shipments" flush actions={w(me!.role) && <Upload path="/api/c/emissions/shipments/upload" label="Load shipments" onDone={() => { ships.reload(); fp.reload(); }} />}>
        {!ships.data ? <Loading /> : <div className="scroll" style={{ maxHeight: 520 }}><table className="t">
          <thead><tr><th>Bill of lading</th><th>Leg</th><th>Mode</th><th>Route</th><th className="n">Tonnes</th><th className="n">km</th><th className="n">kg CO₂e</th><th>Data</th></tr></thead>
          <tbody>{ships.data.map((s) => <tr key={s.id} className="click" onClick={() => setSel(s.id)}><td className="code">{s.bol}</td><td>{s.leg}</td><td>{s.mode}</td><td className="small">{s.origin} to {s.destination}</td>
            <td className="n">{num(s.weight_kg / 1000, 1)}</td><td className="n">{num(s.distance_km)}</td><td className="n">{num(s.kgco2e)}</td><td><Tag tone={s.data_quality === "gps" ? "green" : s.data_quality === "declared" ? "blue" : "yellow"}>{s.data_quality}</Tag></td></tr>)}</tbody></table></div>}
      </Panel>
      {sel && <ShipmentModal id={sel} onClose={() => setSel(null)} />}
    </div>
  );
}

function ShipmentModal({ id, onClose }: { id: string; onClose: () => void }) {
  const { data } = useApi<any>(`/api/c/emissions/shipments/${id}`);
  if (!data) return <Modal title="Shipment" onClose={onClose}><Loading /></Modal>;
  const c = data.calc || {};
  return (
    <Modal wide title={`${data.bol}: ${data.origin} to ${data.destination}`} onClose={onClose}>
      <table className="t calc"><tbody>
        <tr><td>Mode and leg</td><td>{data.mode}, {data.leg} (Scope 3 category {data.leg === "inbound" ? "4" : "9"})</td></tr>
        <tr><td>Weight</td><td>{num(c.tonnes, 3)} t</td></tr>
        <tr><td>Distance ({c.method})</td><td>{num(c.km, 1)} km{c.method === "gps" ? ` from ${data.route.length} GPS points` : ""}</td></tr>
        {Object.entries(c.zones || {}).map(([z, km]) => <tr key={z}><td>Inside {z}</td><td>{num(km as number, 1)} km, weighted by the zone factor</td></tr>)}
        <tr><td>Distance after zone weighting</td><td>{num(c.km_zone_adjusted, 1)} km</td></tr>
        <tr><td>Factor</td><td>{c.factor_kg_per_tkm} kg CO₂e per tonne-km</td></tr>
        <tr><td><b>Emissions</b></td><td><b>{num(c.tonnes, 3)} t x {num(c.km_zone_adjusted, 1)} km x {c.factor_kg_per_tkm} = {num(data.kgco2e, 1)} kg CO₂e</b></td></tr>
        <tr><td>Batch and product</td><td className="code">{data.batch_code || "–"} {data.sku}</td></tr>
        <tr><td>Calculated</td><td>{c.at ? new Date(c.at).toLocaleString() : "–"}</td></tr>
      </tbody></table>
    </Modal>
  );
}

// ================================================================== F8 stockouts
export function StockoutPage() { return <ModuleGate id="stockout"><Stockouts /></ModuleGate>; }
function Stockouts() {
  const { me } = useSession();
  const { data, reload } = useApi<any>("/api/c/stockout");
  const bt = useApi<any>("/api/c/stockout/backtest");
  const [shelf, setShelf] = useState<any>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const open = data.alerts.filter((a: any) => ["open", "acknowledged"].includes(a.status));
  const b = bt.data;
  return (
    <div className="stack">
      <PageHead title="Shelf stockouts" sub="Shelf counts from in-store cameras every few hours plus hourly POS sales: which shelves will be empty before the next count, and how likely that is."
        actions={w(me!.role) && <button className="btn primary" disabled={busy} onClick={() => run(() => api.post("/api/c/stockout/predict"), "Predictions refreshed").then(reload)}>{busy ? "Predicting…" : "Predict now"}</button>} />
      <Figures items={[{ v: num(open.length), l: "shelves likely to run empty", flag: open.length > 0 }, { v: b?.precision != null ? pct(b.precision, 0) : "–", l: "backtest precision, last 14 days" },
        { v: b?.recall != null ? pct(b.recall, 0) : "–", l: "of real stockouts caught in time" }, { v: b?.median_lead_hours != null ? `${b.median_lead_hours} h` : "–", l: "median warning before empty" },
        { v: `${data.devices - data.devices_silent} of ${data.devices}`, l: "cameras reporting", flag: data.devices_silent > 0 }]} />
      <div className="cols wide-left">
        <Panel title="Open alerts" flush>{!open.length ? <Empty title="No shelf is at risk right now" /> : <table className="t">
          <thead><tr><th>Store</th><th>Product</th><th className="n">Chance empty</th><th className="n">Empty in</th><th className="n">Units left</th><th /></tr></thead>
          <tbody>{open.map((a: any) => <tr key={a.id} className="click" onClick={() => setShelf(a)}><td>{a.store}</td><td>{a.product}</td><td className="n"><b style={{ color: a.probability >= 0.75 ? "var(--alert)" : "inherit" }}>{pct(a.probability, 0)}</b></td>
            <td className="n">{a.units_left <= 0 ? <b>now</b> : a.eta_hours != null ? `${a.eta_hours} h` : "–"}</td><td className="n">{num(a.units_left)}</td>
            <td className="n">{w(me!.role) && a.status === "open" && <button className="btn sm ghost" onClick={(e) => { e.stopPropagation(); run(() => api.post(`/api/c/stockout/alerts/${a.id}`, { status: "acknowledged" }), "Store team told").then(reload); }}>Acknowledge</button>}{a.status === "acknowledged" && <Tag tone="blue">acknowledged</Tag>}</td></tr>)}</tbody></table>}</Panel>
        <Panel title="How well it predicts">
          {!b ? <Loading /> : <>
            <p className="small muted">Replaying every shelf count of the last {b.days} days and checking the next count: {num(b.windows)} predictions, {num(b.alerts)} alerts, {num(b.true_positives)} correct, {num(b.missed)} stockouts missed. Threshold {b.threshold} ({b.threshold_source}).</p>
            {b.curve?.length > 0 && <LineChart height={190} yFmt={(v) => `${v.toFixed(0)}%`} series={[
              { name: "Precision", color: "var(--primary)", points: b.curve.filter((c: any) => c.precision != null).map((c: any) => ({ x: String(c.threshold), y: c.precision * 100 })) },
              { name: "Recall", color: "var(--accent)", points: b.curve.filter((c: any) => c.precision != null).map((c: any) => ({ x: String(c.threshold), y: (c.recall || 0) * 100 })) }]} />}
            <p className="small muted">A higher threshold means fewer, surer alerts; a lower one catches more stockouts with more false alarms. Set it under Settings, or leave it to calibrate on your history.</p>
          </>}
        </Panel>
      </div>
      {shelf && <ShelfModal alert={shelf} onClose={() => setShelf(null)} />}
    </div>
  );
}

function ShelfModal({ alert, onClose }: { alert: any; onClose: () => void }) {
  const { data } = useApi<any>(`/api/c/stockout/shelf?store_id=${alert.store_id}&sku=${encodeURIComponent(alert.sku)}`);
  return (
    <Modal wide title={`${alert.product} at ${alert.store}`} onClose={onClose}>
      <ul>{alert.reasons.map((r: string) => <li key={r}>{r}</li>)}</ul>
      {!data ? <Loading /> : <>
        <LineChart height={210} series={[{ name: "Units on the shelf (camera count)", color: "var(--primary)", points: data.observations.map((o: any) => ({ x: new Date(o.at).toLocaleString(undefined, { weekday: "short", hour: "2-digit" }), y: o.units })) }]} />
        <p className="small muted">Counts over the last three days. Sales profile: {data.profile.reduce((a: number, b: number) => a + b, 0).toFixed(0)} units a day, busiest around {(data.profile.indexOf(Math.max(...data.profile)) + 1) % 24}:00.</p>
      </>}
    </Modal>
  );
}
