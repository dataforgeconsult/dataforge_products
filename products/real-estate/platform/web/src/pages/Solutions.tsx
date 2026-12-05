import React, { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ModuleGate, PageHead } from "../components/Shell";
import { BarList, Copy, Empty, ErrorNote, Field, Figures, LineChart, Loading, Mark, Meter, Modal, Panel, Status, Tabs, Tag, useAction, useApi, useToast } from "../components/ui";
import { ago, api, date, fullMoney, money, num, pct } from "../lib/api";
import { can, useSession } from "../lib/session";

const TYPES = ["flat", "terrace", "detached", "land", "commercial"];
const useZones = () => useApi<{ zone: string; city: string }[]>("/api/m/zones").data || [];
const canWrite = (role: string) => can(role, "analyst");

// ================================================================== 1. Entity resolution
export function EntityPage() {
  return <ModuleGate id="entity"><Entity /></ModuleGate>;
}
function Entity() {
  const { me } = useSession();
  const [tab, setTab] = useState<"golden" | "review" | "load" | "test" | "sources">("golden");
  const st = useApi<any>("/api/m/entity/stats");
  const { busy, run } = useAction();
  const w = canWrite(me!.role);
  const s = st.data;
  return (
    <div className="stack">
      <PageHead title="Entity resolution" sub="One golden record per property, built from every CRM export, listing scrape, PDF and registry extract you load."
        actions={<>
          <button className="btn ghost" onClick={() => api.download("/api/m/entity/export.csv", undefined, "golden_properties.csv")}>Export CSV</button>
          {w && <button className="btn primary" disabled={busy} onClick={async () => { const r: any = await run(() => api.post("/api/m/entity/resolve")); if (r) { st.reload(); useToastMsg(r); } }}>
            {busy ? "Resolving…" : "Run resolution"}</button>}
        </>} />
      {s && <Figures items={[
        { v: num(s.source_records), l: "source records" },
        { v: num(s.golden_records), l: "golden properties" },
        { v: pct(s.duplicate_rate), l: "duplicates removed" },
        { v: num(s.multi_source_properties), l: "confirmed by 2+ sources" },
        { v: num(s.pending_review), l: "pairs awaiting review", flag: s.pending_review > 0 },
      ]} />}
      <Tabs tabs={[{ id: "golden", label: "Golden records" }, { id: "review", label: `Review queue${s?.pending_review ? ` (${s.pending_review})` : ""}` }, { id: "load", label: "Load data" },
        { id: "test", label: "Match tester" }, { id: "sources", label: "Coverage" }]} value={tab} onChange={setTab} />
      {tab === "golden" && <Golden />}
      {tab === "review" && <Review onChange={st.reload} canWrite={w} />}
      {tab === "load" && <LoadRecords onDone={st.reload} canWrite={w} />}
      {tab === "test" && <MatchTester />}
      {tab === "sources" && s && <div className="cols">
        <Panel title="Records by source"><BarList items={Object.entries(s.by_source).map(([k, v]) => ({ label: k.replace("_", " "), value: v as number }))} /></Panel>
        <Panel title="Golden properties by zone"><BarList items={Object.entries(s.by_zone).sort((a: any, b: any) => b[1] - a[1]).map(([k, v]) => ({ label: k || "unknown", value: v as number }))} /></Panel>
      </div>}
    </div>
  );
}
let lastToast: ((m: string) => void) | null = null;
function useToastMsg(r: any) {
  lastToast?.(`${num(r.records)} records → ${num(r.golden_records)} golden properties. ${num(r.queued_for_review)} pairs need review.`);
}

function Golden() {
  const toast = useToast();
  lastToast = toast;
  const zones = useZones();
  const [q, setQ] = useState("");
  const [zone, setZone] = useState("");
  const [multi, setMulti] = useState(false);
  const [page, setPage] = useState(1);
  const { data, loading } = useApi<any>(`/api/m/entity/golden?q=${encodeURIComponent(q)}&zone=${encodeURIComponent(zone)}&multi=${multi}&page=${page}&size=50`, [q, zone, multi, page]);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Panel flush title={<div className="row">
      <input placeholder="Search name or address" style={{ width: 260 }} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
      <select style={{ width: 190 }} value={zone} onChange={(e) => { setZone(e.target.value); setPage(1); }} aria-label="Zone"><option value="">All zones</option>{zones.map((z) => <option key={z.zone}>{z.zone}</option>)}</select>
      <label className="check"><input type="checkbox" checked={multi} onChange={(e) => setMulti(e.target.checked)} />Multi-source only</label>
    </div>} actions={data && <span className="small muted">{num(data.total)} properties</span>}>
      {loading ? <Loading /> : !data?.items.length ? <Empty title="No golden records yet">Load data, then run resolution.</Empty> : <>
        <div className="scroll"><table className="t">
          <thead><tr><th>Property</th><th>Zone</th><th>Type</th><th className="n">Size m²</th><th className="n">Units</th><th className="n">List price</th><th>Sources</th><th className="n">Confidence</th></tr></thead>
          <tbody>{data.items.map((g: any) => (
            <tr key={g.id} className="click" onClick={() => setOpen(g.id)}>
              <td><b>{g.name}</b><div className="small muted">{g.address}</div></td><td>{g.zone}</td><td>{g.property_type}</td>
              <td className="n">{num(g.size_m2)}</td><td className="n">{g.units ?? "–"}</td><td className="n">{money(g.list_price)}</td>
              <td>{g.sources.map((s: string) => <Tag key={s}>{s.replace("_", " ")}</Tag>)}</td>
              <td className="n">{g.manual_lock ? <Tag tone="blue">locked</Tag> : pct(g.confidence, 0)}</td>
            </tr>))}</tbody></table></div>
        <div className="row between pb" style={{ padding: "10px 14px" }}>
          <button className="btn sm ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
          <span className="small muted">Page {page} of {Math.max(1, Math.ceil(data.total / 50))}</span>
          <button className="btn sm ghost" disabled={page * 50 >= data.total} onClick={() => setPage(page + 1)}>Next</button>
        </div>
      </>}
      {open && <GoldenModal id={open} onClose={() => setOpen(null)} />}
    </Panel>
  );
}

function GoldenModal({ id, onClose }: { id: string; onClose: () => void }) {
  const { data, reload } = useApi<any>(`/api/m/entity/golden/${id}`);
  const { run } = useAction();
  return (
    <Modal wide title={data?.name || "Property"} onClose={onClose} footer={data && <button className="btn ghost" onClick={() => run(() => api.post(`/api/m/entity/golden/${id}/lock?locked=${!data.manual_lock}`), data.manual_lock ? "Unlocked" : "Locked: resolution will not change this record").then(reload)}>
      {data.manual_lock ? "Unlock record" : "Lock as reviewed"}</button>}>
      {!data ? <Loading /> : <>
        <dl className="kv"><dt>Address</dt><dd>{data.address || "–"}</dd><dt>Zone</dt><dd>{data.zone}</dd><dt>Coordinates</dt><dd>{data.lat ? `${data.lat.toFixed(5)}, ${data.lon.toFixed(5)}` : "not geocoded"}</dd>
          <dt>Size</dt><dd>{num(data.size_m2)} m², {data.units ?? "–"} units, {data.bedrooms ?? "–"} bedrooms</dd><dt>Survivorship</dt><dd className="small">Registry and survey sources win on location; most common name wins; median size; listing and CRM prices.</dd></dl>
        <h3 style={{ margin: "18px 0 8px" }}>{data.records.length} source record{data.records.length === 1 ? "" : "s"}</h3>
        <table className="t"><thead><tr><th>Source</th><th>ID</th><th>Name as recorded</th><th>Address</th><th className="n">Size</th><th className="n">Match</th></tr></thead>
          <tbody>{data.records.map((r: any) => <tr key={r.id}><td><Tag>{r.source}</Tag></td><td className="small">{r.external_id}</td><td>{r.name}</td><td className="small">{r.address}</td>
            <td className="n">{num(r.size_m2)}</td><td className="n">{pct(r.match_score, 0)}</td></tr>)}</tbody></table>
      </>}
    </Modal>
  );
}

function Review({ onChange, canWrite: w }: { onChange: () => void; canWrite: boolean }) {
  const { data, loading, reload } = useApi<any[]>("/api/m/entity/review");
  const { run, busy } = useAction();
  if (loading) return <Loading />;
  if (!data?.length) return <Panel><Empty title="Nothing to review">Borderline matches (scores between 65% and 85%) appear here for a data steward to decide.</Empty></Panel>;
  const fields = ["source", "name", "address", "zone", "property_type", "size_m2", "units", "bedrooms"];
  return (
    <div className="stack">
      {data.slice(0, 20).map((d) => (
        <Panel key={d.id} title={<div className="row"><b>Score {pct(d.score, 0)}</b>{d.breakdown.distance_m != null && <span className="small muted">{num(d.breakdown.distance_m)} m apart</span>}
          {d.breakdown.reasons?.map((r: string) => <Tag key={r} tone="yellow">{r}</Tag>)}</div>}
          actions={w && <>
            <button className="btn sm ghost" disabled={busy} onClick={() => run(() => api.post(`/api/m/entity/review/${d.id}`, { status: "rejected" }), "Kept separate. They won't be linked again.").then(() => { reload(); onChange(); })}>Keep separate</button>
            <button className="btn sm primary" disabled={busy} onClick={() => run(() => api.post(`/api/m/entity/review/${d.id}`, { status: "merged" }), "Merged").then(() => { reload(); onChange(); })}>Same property, merge</button>
          </>}>
          <table className="t"><thead><tr><th /><th>Record A</th><th>Record B</th><th className="n">Similarity</th></tr></thead>
            <tbody>{fields.map((f) => {
              const part = ({ name: "name", address: "address", size_m2: "size", units: "units", property_type: "type" } as any)[f];
              const v = part ? d.breakdown.parts[part] : null;
              return <tr key={f}><td className="muted">{f.replace("_", " ")}</td><td>{d.a?.[f] ?? "–"}</td><td>{d.b?.[f] ?? "–"}</td><td className="n">{v == null ? "" : pct(v, 0)}</td></tr>;
            })}</tbody></table>
        </Panel>
      ))}
    </div>
  );
}

function LoadRecords({ onDone, canWrite: w }: { onDone: () => void; canWrite: boolean }) {
  const [source, setSource] = useState("crm");
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<any>(null);
  const { busy, run } = useAction();
  if (!w) return <div className="note">Viewers can't load data.</div>;
  const template = "external_id,name,address,zone,property_type,lat,lon,size_m2,units,bedrooms,price\nCRM-0001,Palm Grove Residences,12 Bourdillon Road,Ikoyi,flat,6.4521,3.4349,220,8,3,350000000\n";
  return (
    <div className="cols">
      <Panel title="Upload records">
        <form onSubmit={async (e) => {
          e.preventDefault();
          if (!file) return;
          const fd = new FormData();
          fd.append("source", source); fd.append("resolve", "true"); fd.append("file", file);
          const r = await run(() => api.form("/api/m/entity/upload", fd), "Loaded and resolved");
          if (r) { setRes(r); onDone(); }
        }}>
          <Field label="Source system" hint="Records from more trusted sources win when building golden records."><select value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="registry">Land registry extract (most trusted)</option><option value="survey">Survey plans</option><option value="crm">CRM export</option>
            <option value="pdf">PDF / brochure extraction</option><option value="listing_scrape">Listing scrape</option></select></Field>
          <Field label="File" hint="CSV, Excel (.xlsx), JSON or JSON Lines, up to 25 MB. Column names are matched automatically."><input type="file" accept=".csv,.xlsx,.xls,.json,.jsonl" onChange={(e) => setFile(e.target.files?.[0] || null)} /></Field>
          <div className="row"><button className="btn primary" disabled={!file || busy}>{busy ? "Loading…" : "Load and resolve"}</button>
            <button type="button" className="linkbtn small" onClick={() => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([template], { type: "text/csv" })); a.download = "records_template.csv"; a.click(); }}>Download a template</button></div>
        </form>
        {res && <div className="note good" style={{ marginTop: 14 }}>{res.created} new, {res.updated} updated, {res.geocoded} geocoded, {res.skipped} skipped.
          {res.resolution && <> Now {num(res.resolution.golden_records)} golden properties; {res.resolution.queued_for_review} pairs need review.</>}</div>}
      </Panel>
      <Panel title="How columns are recognised">
        <dl className="kv small">
          <dt>Name</dt><dd>name, property_name, title, building, estate</dd><dt>Address</dt><dd>address, location, street</dd>
          <dt>Zone</dt><dd>zone, area, neighbourhood, district, lga</dd><dt>Coordinates</dt><dd>lat/latitude, lon/lng/longitude (geocoded from the address when missing)</dd>
          <dt>Size</dt><dd>size_m2, size, sqm, floor_area</dd><dt>Price</dt><dd>price, asking_price, amount (₦ and commas are fine)</dd>
          <dt>Identifier</dt><dd>external_id, id, ref, listing_id; re-uploading the same ID updates the record</dd>
        </dl>
        <p className="small muted" style={{ marginTop: 12 }}>For millions of records, run the Spark job described in the deployment guide.</p>
      </Panel>
    </div>
  );
}

function MatchTester() {
  const [a, setA] = useState({ name: "Admiralty Court Block B", address: "12 Admiralty Way, Lekki Phase 1", size_m2: "210", units: "8" });
  const [b, setB] = useState({ name: "ADMIRALTY CT BLK B", address: "12 Admiralty Way Lekki", size_m2: "205", units: "8" });
  const [r, setR] = useState<any>(null);
  const { run } = useAction();
  const form = (v: any, set: any, label: string) => (
    <Panel title={label}>{Object.keys(v).map((k) => <Field key={k} label={k.replace("_", " ")}><input value={v[k]} onChange={(e) => set({ ...v, [k]: e.target.value })} /></Field>)}</Panel>
  );
  return (
    <div className="stack">
      <div className="cols">{form(a, setA, "Record A")}{form(b, setB, "Record B")}</div>
      <div><button className="btn primary" onClick={async () => setR(await run(() => api.post("/api/m/entity/compare", { a, b })))}>Compare</button></div>
      {r && <Panel title={<div className="row"><h3>{pct(r.score, 0)} similar</h3><Status s={r.decision === "match" ? "merged" : r.decision === "review" ? "review" : "rejected"} />
        <span className="small muted">{r.decision === "match" ? "Auto-merged" : r.decision === "review" ? "Sent to the review queue" : "Treated as different properties"}</span></div>}>
        {Object.entries(r.parts).map(([k, v]) => v == null ? null : <Meter key={k} label={k} value={v as number} fmt={(x) => pct(x, 0)} />)}
        {r.reasons.length > 0 && <p className="small" style={{ marginTop: 10 }}>Rules applied: {r.reasons.join("; ")}</p>}
      </Panel>}
    </div>
  );
}

// ================================================================== 4. AVM
export function AvmPage() { return <ModuleGate id="avm"><Avm /></ModuleGate>; }
function Avm() {
  const { me } = useSession();
  const zones = useZones();
  const model = useApi<any>("/api/m/avm/model");
  const recent = useApi<any[]>("/api/m/avm/valuations");
  const [f, setF] = useState({ zone: "Lekki Phase 1", property_type: "flat", size_m2: 150, bedrooms: 3, age_years: 5, condition: "good", reference: "" });
  const [v, setV] = useState<any>(null);
  const { busy, run } = useAction();
  const w = canWrite(me!.role);
  const cur = model.data?.versions?.find((x: any) => x.active);
  async function value(e?: React.FormEvent) {
    e?.preventDefault();
    const r = await run(() => api.post("/api/m/avm/value", f));
    if (r) { setV(r); recent.reload(); }
  }
  const set = (k: string, n = false) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: n ? +e.target.value : e.target.value });
  const span = v ? v.high - v.low : 1;
  return (
    <div className="stack">
      <PageHead title="Automated valuation" sub="Instant, explainable valuations with an 80% confidence band and the comparable sales behind them." />
      <div className="cols wide-right">
        <Panel title="Property">
          <form onSubmit={value}>
            <Field label="Zone"><select value={f.zone} onChange={set("zone")}>{zones.map((z) => <option key={z.zone} value={z.zone}>{z.zone} ({z.city})</option>)}</select></Field>
            <div className="grid2">
              <Field label="Type"><select value={f.property_type} onChange={set("property_type")}>{TYPES.map((t) => <option key={t}>{t}</option>)}</select></Field>
              <Field label="Size (m²)"><input type="number" min="10" value={f.size_m2} onChange={set("size_m2", true)} /></Field>
              <Field label="Bedrooms"><input type="number" min="0" value={f.bedrooms} onChange={set("bedrooms", true)} /></Field>
              <Field label="Age (years)"><input type="number" min="0" value={f.age_years} onChange={set("age_years", true)} /></Field>
            </div>
            <Field label="Condition"><select value={f.condition} onChange={set("condition")}>
              <option value="excellent">Newly built or excellent</option><option value="good">Good</option><option value="fair">Fair, needs work</option><option value="poor">Poor</option></select></Field>
            <Field label="Reference (optional)" hint="Loan or file number, stored with the valuation"><input value={f.reference} onChange={set("reference")} /></Field>
            <button className="btn primary" disabled={busy || !w}>{busy ? "Valuing…" : "Value property"}</button>
          </form>
        </Panel>
        <Panel flush title="Valuation">
          {!v ? <Empty title="Enter a property to value it">Results include the confidence band, what drove the value and five comparable sales.</Empty> : <>
            <div className="readout">
              <div className="row between"><span className="muted">Estimated market value</span><Status s={v.confidence} /></div>
              <div className="big" style={{ marginTop: 8 }}>{fullMoney(v.value)}</div>
              <div className="band" aria-label={`Range ${fullMoney(v.low)} to ${fullMoney(v.high)}`}>
                <div className="rail" /><div className="rng" style={{ left: "10%", width: "80%" }} />
                <div className="pin" style={{ left: `${10 + ((v.value - v.low) / span) * 80}%` }} />
              </div>
              <div className="row between small"><span>{money(v.low)} low</span><span className="muted">80% of comparable outcomes fall in this range</span><span>{money(v.high)} high</span></div>
              <p className="small muted" style={{ marginTop: 12 }}>{fullMoney(v.price_per_m2)} per m² · {v.method}</p>
            </div>
            <div className="pb">
              <h3 style={{ marginBottom: 8 }}>What moved the value</h3>
              {v.drivers.map((d: any) => (
                <div key={d.factor} className="meter"><span>{d.factor}</span>
                  <div className="bar"><i style={{ width: `${Math.min(100, Math.abs(d.effect_pct))}%`, background: d.effect_pct >= 0 ? "var(--verdigris)" : "var(--alert)" }} /></div>
                  <span className="num" style={{ textAlign: "right" }}>{d.effect_pct > 0 ? "+" : ""}{d.effect_pct}%</span></div>))}
              <h3 style={{ margin: "18px 0 8px" }}>Comparable sales</h3>
              <table className="t"><thead><tr><th>Date</th><th>Type</th><th className="n">Size</th><th className="n">Price</th><th className="n">per m²</th><th className="n">Distance</th></tr></thead>
                <tbody>{v.comparables.map((c: any, i: number) => <tr key={i}><td>{date(c.date)}</td><td>{c.property_type}</td><td className="n">{num(c.size_m2)}</td>
                  <td className="n">{money(c.price)}</td><td className="n">{money(c.price_per_m2)}</td><td className="n">{num(c.distance_m)} m</td></tr>)}</tbody></table>
              <p className="small muted" style={{ marginTop: 12 }}>{v.disclaimer}</p>
            </div>
          </>}
        </Panel>
      </div>
      <div className="cols">
        <Panel title="Model" actions={w && <button className="btn sm" onClick={() => run(() => api.post("/api/m/avm/train"), "Model retrained").then(() => model.reload())}>Retrain</button>}>
          {cur ? <dl className="kv"><dt>Version</dt><dd>v{cur.version}, trained {ago(cur.created_at)} on {num(cur.metrics.n_train)} sales</dd>
            <dt>Median error</dt><dd>{pct(cur.metrics.median_ape)} (within 10%: {pct(cur.metrics.within_10pct, 0)}; within 20%: {pct(cur.metrics.within_20pct, 0)})</dd>
            <dt>Band coverage</dt><dd>{pct(cur.metrics.band_coverage_80, 0)} of held-out sales inside the 80% band</dd><dt>Engine</dt><dd>{cur.metrics.backend}</dd></dl>
            : <p className="muted">No trained model yet: valuations use the calibrated hedonic prior. Load at least {model.data?.min_train ?? 80} sales ({num(model.data?.transactions)} loaded) and retrain.</p>}
          {w && <TxUpload onDone={model.reload} />}
        </Panel>
        <Panel title="Batch valuation">
          <p className="muted small">Upload a CSV with zone, property_type, size_m2, bedrooms, age_years, condition (and optional reference). You get the same file back with value, low, high and confidence columns.</p>
          <BatchValue />
        </Panel>
      </div>
      <Panel title="Recent valuations" flush>
        {!recent.data?.length ? <Empty title="No valuations yet" /> : <div className="scroll"><table className="t">
          <thead><tr><th>When</th><th>Property</th><th className="n">Value</th><th className="n">Range</th><th>Confidence</th><th>Reference</th><th>By</th></tr></thead>
          <tbody>{recent.data.map((r) => <tr key={r.id}><td className="muted">{ago(r.created_at)}</td><td>{r.inputs.zone}, {r.inputs.property_type}, {r.inputs.size_m2} m²</td>
            <td className="n">{money(r.value)}</td><td className="n small">{money(r.low)} – {money(r.high)}</td><td><Status s={r.confidence} /></td><td>{r.reference}</td><td className="small muted">{r.requested_by}</td></tr>)}</tbody></table></div>}
      </Panel>
    </div>
  );
}

function TxUpload({ onDone }: { onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const { busy, run } = useAction();
  return (
    <form className="row" style={{ marginTop: 14 }} onSubmit={async (e) => {
      e.preventDefault();
      if (!file) return;
      const fd = new FormData(); fd.append("kind", "sale"); fd.append("file", file);
      const r: any = await run(() => api.form("/api/m/transactions/upload", fd));
      if (r) { onDone(); alert(`${r.loaded} sales loaded${r.errors.length ? `, ${r.errors.length} rows rejected (first: row ${r.errors[0].row}: ${r.errors[0].error})` : ""}`); }
    }}>
      <input type="file" accept=".csv,.xlsx,.json" style={{ maxWidth: 260 }} onChange={(e) => setFile(e.target.files?.[0] || null)} aria-label="Sales file" />
      <button className="btn sm" disabled={!file || busy}>Upload sales</button>
      <span className="small muted">Columns: date, zone, property_type, size_m2, price, bedrooms, age_years, condition, lat, lon</span>
    </form>
  );
}

function BatchValue() {
  const [file, setFile] = useState<File | null>(null);
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  return (
    <form className="row" onSubmit={async (e) => {
      e.preventDefault(); if (!file) return;
      setBusy(true);
      const fd = new FormData(); fd.append("file", file);
      try { await api.download("/api/m/avm/batch", fd, "valuations.csv"); toast("Valuations downloaded"); } catch (er: any) { toast(er.message, true); } finally { setBusy(false); }
    }}>
      <input type="file" accept=".csv,.xlsx" style={{ maxWidth: 260 }} onChange={(e) => setFile(e.target.files?.[0] || null)} aria-label="Properties file" />
      <button className="btn sm primary" disabled={!file || busy}>{busy ? "Valuing…" : "Value file"}</button>
    </form>
  );
}

// ================================================================== 7. Price index
export function IndexPage() { return <ModuleGate id="index"><PriceIndex /></ModuleGate>; }
function PriceIndex() {
  const { me } = useSession();
  const avail = useApi<any[]>("/api/m/index/available");
  const [zone, setZone] = useState("ALL");
  const [method, setMethod] = useState("hedonic");
  const s = useApi<any>(`/api/m/index/series?zone=${encodeURIComponent(zone)}&method=${method}`, [zone, method]);
  const { busy, run } = useAction();
  const pts = s.data?.points || [];
  const w = canWrite(me!.role);
  const last = pts[pts.length - 1];
  const yoy = pts.length > 12 ? (last.value / pts[pts.length - 13].value - 1) : null;
  const mom = pts.length > 1 ? (last.value / pts[pts.length - 2].value - 1) : null;
  const zonesAvail = Array.from(new Set((avail.data || []).filter((a) => a.method === method).map((a) => a.zone)));
  const methods = Array.from(new Set((avail.data || []).filter((a) => a.zone === zone).map((a) => a.method)));
  const slug = me!.org!.slug;
  return (
    <div className="stack">
      <PageHead title="Price index" sub="Monthly hedonic and repeat-sales indices with 95% confidence intervals, rebased to 100 in the first month."
        actions={w && <button className="btn primary" disabled={busy} onClick={() => run(() => api.post("/api/m/index/compute"), "Index recomputed").then(() => { avail.reload(); s.reload(); })}>{busy ? "Computing…" : "Recompute"}</button>} />
      {last && <Figures items={[
        { v: last.value.toFixed(1), l: `index, ${last.period}` },
        { v: mom == null ? "–" : `${(mom * 100).toFixed(1)}%`, l: "month on month" },
        { v: yoy == null ? "–" : `${(yoy * 100).toFixed(1)}%`, l: "year on year" },
        { v: num(pts.reduce((a: number, p: any) => a + p.n_obs, 0)), l: "observations" },
        { v: pts.filter((p: any) => p.published).length, l: "months published" },
      ]} />}
      <Panel title={<div className="row">
        <select style={{ width: 220 }} value={zone} onChange={(e) => setZone(e.target.value)} aria-label="Zone">{zonesAvail.map((z) => <option key={z} value={z}>{z === "ALL" ? "All zones (composite)" : z}</option>)}</select>
        <div className="seg">{["hedonic", "repeat_sales"].map((m) => <button key={m} aria-pressed={method === m} disabled={!methods.includes(m)} onClick={() => setMethod(m)}>{m === "hedonic" ? "Hedonic" : "Repeat sales"}</button>)}</div>
      </div>}>
        {s.loading ? <Loading /> : pts.length ? <LineChart height={300} series={[{ name: method === "hedonic" ? "Hedonic index" : "Repeat-sales index", color: "var(--verdigris)", points: pts.map((p: any) => ({ x: p.period, y: p.value })) }]}
          band={pts.map((p: any) => ({ x: p.period, lo: p.ci_low, hi: p.ci_high }))} />
          : <Empty title="No index yet">Load sales transactions (Valuation page), then recompute.</Empty>}
      </Panel>
      <div className="cols">
        <Panel title="Publish">
          <p className="muted small">Published months are served without sign-in for partners, press and investors. Unpublished months stay internal while you review them.</p>
          {pts.length > 0 && w && <form className="row" onSubmit={async (e) => { e.preventDefault(); const fd = new FormData(e.currentTarget); await run(() => api.post("/api/m/index/publish", { through_period: fd.get("p") }), "Published"); s.reload(); }}>
            <select name="p" style={{ width: 160 }} defaultValue={pts[Math.max(0, pts.length - 2)].period} aria-label="Through period">{pts.map((p: any) => <option key={p.period}>{p.period}</option>)}</select>
            <button className="btn">Publish through this month</button></form>}
          <p className="small" style={{ marginTop: 12 }}>Public endpoint: <code>{location.origin}/api/public/index/{slug}?zone=ALL</code> <Copy text={`${location.origin}/api/public/index/${slug}?zone=ALL`} /></p>
        </Panel>
        <Panel title="Monthly values" flush><div className="scroll" style={{ maxHeight: 320 }}><table className="t">
          <thead><tr><th>Month</th><th className="n">Index</th><th className="n">95% interval</th><th className="n">Obs</th><th /></tr></thead>
          <tbody>{pts.slice().reverse().map((p: any) => <tr key={p.period}><td>{p.period}</td><td className="n"><b>{p.value.toFixed(1)}</b></td><td className="n small">{p.ci_low.toFixed(1)} – {p.ci_high.toFixed(1)}</td><td className="n">{p.n_obs}</td><td>{p.published && <Tag tone="green">public</Tag>}</td></tr>)}</tbody>
        </table></div></Panel>
      </div>
    </div>
  );
}

// ================================================================== 2. Land registry
export function RegistryPage() { return <ModuleGate id="registry"><Registry /></ModuleGate>; }
function Registry() {
  const { me } = useSession();
  const [tab, setTab] = useState<"verify" | "titles" | "register" | "ledger">("verify");
  const titles = useApi<any[]>("/api/m/registry/titles");
  const chain = useApi<any>("/api/m/registry/chain");
  const w = canWrite(me!.role);
  const t = titles.data || [];
  return (
    <div className="stack">
      <PageHead title="Land registry ledger" sub="Every title document is hashed onto a signed, hash-chained ledger. Verification recomputes the hash and checks the chain, so a forged or altered document fails on sight." />
      <Figures items={[
        { v: num(t.length), l: "titles registered" },
        { v: num(t.filter((x) => x.status === "anchored").length), l: "anchored in signed blocks" },
        { v: num(t.filter((x) => x.status === "pending").length), l: "awaiting next block" },
        { v: num(t.filter((x) => x.status === "disputed").length), l: "disputed", flag: t.some((x) => x.status === "disputed") },
        { v: chain.data ? (chain.data.integrity.valid ? "Intact" : "Broken") : "–", l: `ledger, ${chain.data?.integrity.blocks ?? 0} blocks`, flag: chain.data && !chain.data.integrity.valid },
      ]} />
      <Tabs tabs={[{ id: "verify", label: "Verify a title" }, { id: "titles", label: "Titles" }, ...(w ? [{ id: "register" as const, label: "Register a title" }] : []), { id: "ledger", label: "Ledger" }]} value={tab} onChange={setTab} />
      {tab === "verify" && <Verify />}
      {tab === "titles" && <Titles rows={t} reload={titles.reload} canWrite={w} />}
      {tab === "register" && <Register onDone={() => { titles.reload(); setTab("titles"); }} />}
      {tab === "ledger" && <Ledger data={chain.data} reload={() => { chain.reload(); titles.reload(); }} canWrite={w} />}
    </div>
  );
}

function Verify() {
  const [no, setNo] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [r, setR] = useState<any>(null);
  const { busy, run } = useAction();
  return (
    <div className="cols wide-right">
      <Panel title="Check a document">
        <form onSubmit={async (e) => {
          e.preventDefault();
          const fd = new FormData(); fd.append("title_no", no); if (file) fd.append("file", file);
          setR(await run(() => api.form("/api/m/registry/verify", fd)));
        }}>
          <Field label="Title number"><input required value={no} onChange={(e) => setNo(e.target.value)} placeholder="LA/55/1234/2019" /></Field>
          <Field label="Document presented (optional)" hint="Upload the PDF or scan you were given. It never leaves this workspace; only its SHA-256 fingerprint is compared."><input type="file" onChange={(e) => setFile(e.target.files?.[0] || null)} /></Field>
          <button className="btn primary" disabled={busy}>Verify</button>
        </form>
      </Panel>
      <Panel title="Result">
        {!r ? <Empty title="Enter a title number">Add the document you were shown to check it hasn't been altered.</Empty> : <>
          <div className="row" style={{ marginBottom: 12 }}><h2 style={{ fontSize: 22 }}>{r.title_no}</h2><Status s={r.status} /></div>
          <div className={`note ${r.status === "verified" ? "good" : r.status === "pending" ? "warn" : "bad"}`} style={{ marginBottom: 14 }}>
            {({ verified: "Genuine: this document matches the registered title and the ledger is intact.", pending: "Registered, waiting for the next signed block. Document checks below still apply.",
              tampered: "Do not rely on this document. It does not match what was registered.", disputed: "This title is under dispute. Do not complete a transaction until it is resolved.",
              not_found: "No title with this number is registered here.", revoked: "This title has been revoked." } as any)[r.status]}</div>
          <ul className="checks">{r.checks.map((c: any) => <li key={c.check}><Mark s={c.ok ? "y" : c.check.startsWith("Anchored") ? "p" : "n"} /><div><b>{c.check}</b><div className="small muted">{c.detail}</div></div></li>)}</ul>
          {r.history?.length > 0 && <><h3 style={{ margin: "16px 0 6px" }}>History</h3>
            <table className="t"><tbody>{r.history.map((h: any) => <tr key={h.seq}><td>#{h.seq}</td><td><Tag>{h.event}</Tag></td><td>{date(h.at)}</td><td className="small muted">{h.block ? `block ${h.block}` : "pending"}</td></tr>)}</tbody></table></>}
        </>}
      </Panel>
    </div>
  );
}

function Titles({ rows, reload, canWrite: w }: { rows: any[]; reload: () => void; canWrite: boolean }) {
  const [q, setQ] = useState("");
  const [ev, setEv] = useState<{ t: any; kind: string } | null>(null);
  const [text, setText] = useState("");
  const { run } = useAction();
  const shown = rows.filter((r) => !q || `${r.title_no} ${r.lga} ${r.plot_ref}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <Panel flush title={<input placeholder="Search title number, LGA or plot" style={{ width: 300 }} value={q} onChange={(e) => setQ(e.target.value)} />}>
      {!rows.length ? <Empty title="No titles registered" /> : <div className="scroll"><table className="t">
        <thead><tr><th>Title</th><th>Type</th><th>LGA</th><th>Owner (tokenised)</th><th className="n">Area m²</th><th>Block</th><th>Status</th><th /></tr></thead>
        <tbody>{shown.map((t) => (
          <tr key={t.id}><td><b>{t.title_no}</b><div className="small muted">{t.plot_ref}</div></td><td>{t.title_type}</td><td>{t.lga}, {t.state}</td>
            <td><code>{t.owner_token.slice(0, 22)}</code></td><td className="n">{num(t.area_m2)}</td><td>{t.block_height ?? "–"}</td>
            <td><Status s={t.status} />{t.dispute_note && <div className="small muted" style={{ maxWidth: 240 }}>{t.dispute_note}</div>}</td>
            <td className="n">{w && t.status !== "revoked" && <select style={{ height: 30, width: 130 }} value="" aria-label="Record event" onChange={(e) => { setEv({ t, kind: e.target.value }); setText(""); }}>
              <option value="">Record event</option>{t.status === "disputed" ? <option value="resolve">Resolve dispute</option> : <><option value="transfer">Transfer</option><option value="dispute">Dispute</option></>}<option value="revoke">Revoke</option></select>}</td></tr>
        ))}</tbody></table></div>}
      {ev && <Modal title={`${ev.kind[0].toUpperCase() + ev.kind.slice(1)}: ${ev.t.title_no}`} onClose={() => setEv(null)}
        footer={<><button className="btn ghost" onClick={() => setEv(null)}>Cancel</button><button className={`btn ${ev.kind === "revoke" ? "danger" : "primary"}`} onClick={async () => {
          const payload = ev.kind === "transfer" ? { new_owner_name: text } : ev.kind === "dispute" ? { reason: text } : { note: text };
          const r = await run(() => api.post(`/api/m/registry/titles/${ev.t.id}/events`, { event: ev.kind, payload }), "Recorded on the ledger");
          if (r) { setEv(null); reload(); }
        }}>Record on ledger</button></>}>
        <Field label={ev.kind === "transfer" ? "New owner's full name" : ev.kind === "dispute" ? "Reason (court, claimant, reference)" : "Note"}
          hint={ev.kind === "transfer" ? "Tokenised before it is stored; the name is never written to the ledger." : "Entries are permanent and appear in the title's history."}>
          <input value={text} onChange={(e) => setText(e.target.value)} autoFocus /></Field>
      </Modal>}
    </Panel>
  );
}

function Register({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ title_no: "", title_type: "C of O", owner_name: "", lga: "", state: "Lagos", area_m2: "", plot_ref: "" });
  const [file, setFile] = useState<File | null>(null);
  const { busy, run } = useAction();
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  return (
    <Panel title="Register a title">
      <form style={{ maxWidth: 720 }} onSubmit={async (e) => {
        e.preventDefault();
        const fd = new FormData(); Object.entries(f).forEach(([k, v]) => v && fd.append(k, v)); if (file) fd.append("file", file);
        const r: any = await run(() => api.form("/api/m/registry/titles", fd));
        if (r) { alert(r.status === "disputed" ? `Registered but flagged: ${r.dispute_note}` : `Registered. Document fingerprint ${r.doc_hash.slice(0, 16)}… will be sealed into the next block.`); onDone(); }
      }}>
        <div className="grid2">
          <Field label="Title number"><input required value={f.title_no} onChange={set("title_no")} /></Field>
          <Field label="Instrument"><select value={f.title_type} onChange={set("title_type")}>{["C of O", "Governor's Consent", "Deed of Assignment", "Registered Survey", "Gazette", "Right of Occupancy"].map((x) => <option key={x}>{x}</option>)}</select></Field>
          <Field label="Owner's full name" hint="Stored only as a token; the original is encrypted in the privacy vault."><input required value={f.owner_name} onChange={set("owner_name")} /></Field>
          <Field label="Plot reference"><input value={f.plot_ref} onChange={set("plot_ref")} /></Field>
          <Field label="LGA"><input value={f.lga} onChange={set("lga")} /></Field>
          <Field label="State"><input value={f.state} onChange={set("state")} /></Field>
          <Field label="Area (m²)"><input type="number" value={f.area_m2} onChange={set("area_m2")} /></Field>
          <Field label="Scanned document" hint="PDF or image. Its text is extracted by OCR for search."><input type="file" accept=".pdf,image/*" onChange={(e) => setFile(e.target.files?.[0] || null)} /></Field>
        </div>
        <button className="btn primary" disabled={busy}>Register</button>
      </form>
    </Panel>
  );
}

function Ledger({ data, reload, canWrite: w }: { data: any; reload: () => void; canWrite: boolean }) {
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <div className={`note ${data.integrity.valid ? "good" : "bad"} row between`}>
        <span>{data.integrity.valid ? `Ledger intact: ${data.integrity.entries} entries in ${data.integrity.blocks} signed blocks. Signing key ${data.key_id}.` : `Ledger integrity check failed at ${data.integrity.broken_at_seq ? `entry ${data.integrity.broken_at_seq}` : `block ${data.integrity.broken_at_block}`}. Contact DataForge support.`}</span>
        {w && <button className="btn sm" disabled={busy} onClick={() => run(() => api.post("/api/m/registry/seal"), "Block sealed").then(reload)}>Seal pending entries now</button>}
      </div>
      <Panel title="Signed blocks" flush><table className="t">
        <thead><tr><th>Height</th><th>Sealed</th><th className="n">Entries</th><th>Merkle root</th><th>Block hash</th><th>Anchor</th></tr></thead>
        <tbody>{data.blocks.map((b: any) => <tr key={b.id}><td><b>{b.height}</b></td><td>{date(b.at)}</td><td className="n">{b.entry_count}</td><td><code>{b.merkle_root.slice(0, 16)}…</code></td>
          <td><code>{b.block_hash.slice(0, 16)}…</code></td><td className="small muted">{b.anchor_ref}</td></tr>)}</tbody></table></Panel>
      <Panel title="Registry public key" actions={<Copy text={data.public_key_pem} />}>
        <p className="small muted">Anyone can check a block signature with this Ed25519 key, independently of DataForge.</p>
        <pre className="code">{data.public_key_pem}</pre>
      </Panel>
    </div>
  );
}

// ================================================================== 3. Rent risk
export function RentRiskPage() { return <ModuleGate id="rentrisk"><RentRisk /></ModuleGate>; }
function RentRisk() {
  const { me } = useSession();
  const [tab, setTab] = useState<"tenants" | "score" | "model">("tenants");
  const p = useApi<any>("/api/m/rentrisk/portfolio");
  const { busy, run } = useAction();
  const [open, setOpen] = useState<any>(null);
  const [band, setBand] = useState("");
  const w = canWrite(me!.role);
  const d = p.data;
  return (
    <div className="stack">
      <PageHead title="Rent default prediction" sub="Each tenant's probability of missing or paying more than 7 days late on the next rent, with the reasons and what to do about it."
        actions={w && <button className="btn" disabled={busy} onClick={() => run(() => api.post("/api/m/rentrisk/rescore"), "Portfolio re-scored").then(p.reload)}>Re-score now</button>} />
      {d && <Figures items={[
        { v: money(d.rent_roll_monthly), l: "monthly rent roll" },
        { v: money(d.expected_loss_monthly), l: "expected loss this month", flag: d.expected_loss_pct > 8 },
        { v: `${d.expected_loss_pct}%`, l: "of rent at risk" },
        { v: num(d.bands.high), l: "high-risk tenants", flag: d.bands.high > 0 },
        { v: num(d.bands.medium), l: "medium risk" },
      ]} />}
      <Tabs tabs={[{ id: "tenants", label: "Tenants" }, { id: "score", label: "Score an applicant" }, { id: "model", label: "Model" }]} value={tab} onChange={setTab} />
      {tab === "tenants" && (p.loading ? <Loading /> : !d?.tenants.length ? <Panel><Empty title="No tenants loaded">Load sample data from Get started, or send tenants and payment history to the API.</Empty></Panel> :
        <Panel flush title={<div className="seg">{["", "high", "medium", "low"].map((b) => <button key={b} aria-pressed={band === b} onClick={() => setBand(b)}>{b || "All"}</button>)}</div>}>
          <div className="scroll"><table className="t">
            <thead><tr><th>Tenant</th><th>Property</th><th className="n">Rent / month</th><th className="n">Probability</th><th>Band</th><th>Main reason</th><th>Next action</th></tr></thead>
            <tbody>{d.tenants.filter((t: any) => !band || t.band === band).map((t: any) => (
              <tr key={t.id} className="click" onClick={() => setOpen(t)}><td><b>{t.ref}</b><div className="small muted">{t.tenancy_months} months</div></td><td className="small">{t.property_name}</td>
                <td className="n">{money(t.monthly_rent)}</td><td className="n"><b>{pct(t.score, 0)}</b></td><td><Status s={t.band} /></td>
                <td className="small">{t.factors?.[0] ? `${t.factors[0].factor} ${t.factors[0].direction}` : "–"}</td><td className="small">{t.actions?.[0]?.detail}</td></tr>
            ))}</tbody></table></div>
        </Panel>)}
      {tab === "score" && <ScoreApplicant canWrite={w} />}
      {tab === "model" && <RiskModel canWrite={w} />}
      {open && <Modal title={`${open.ref}: ${pct(open.score, 1)} risk`} onClose={() => setOpen(null)} wide>
        <div className="cols">
          <div><h3 style={{ marginBottom: 8 }}>Why</h3>{open.factors.map((f: any) => (
            <div key={f.feature} className="meter" style={{ gridTemplateColumns: "1fr 1fr 70px" }}><span>{f.factor}</span>
              <div className="bar"><i style={{ width: `${Math.min(100, Math.abs(f.impact) * 300)}%`, background: f.impact > 0 ? "var(--alert)" : "var(--verdigris)" }} /></div>
              <span className="num" style={{ textAlign: "right" }}>{f.impact > 0 ? "+" : ""}{(f.impact * 100).toFixed(1)} pts</span></div>))}</div>
          <div><h3 style={{ marginBottom: 8 }}>Recommended actions</h3><ul className="checks">{open.actions.map((a: any) => <li key={a.type}><Tag>{a.type}</Tag><span>{a.detail}</span></li>)}</ul>
            <dl className="kv small" style={{ marginTop: 14 }}><dt>Mobile money</dt><dd>{open.mobile_money}</dd><dt>Utility record</dt><dd>{pct(open.utility_on_time_ratio, 0)} on time</dd><dt>Deposit</dt><dd>{open.deposit_months} months</dd><dt>Scored</dt><dd>{ago(open.scored_at)}</dd></dl></div>
        </div>
      </Modal>}
    </div>
  );
}

function ScoreApplicant({ canWrite: w }: { canWrite: boolean }) {
  const [f, setF] = useState({ monthly_rent: 650000, income_monthly: 1800000, on_time_payments_12m: 10, tenancy_months: 12, mobile_money: "partial", utility_on_time: 0.8, deposit_months: 1 });
  const [r, setR] = useState<any>(null);
  const { busy, run } = useAction();
  const set = (k: string, n = true) => (e: any) => setF({ ...f, [k]: n ? +e.target.value : e.target.value });
  return (
    <div className="cols">
      <Panel title="Applicant or tenant">
        <form onSubmit={async (e) => { e.preventDefault(); setR(await run(() => api.post("/api/m/rentrisk/score", f))); }}>
          <div className="grid2">
            <Field label="Monthly rent (₦)"><input type="number" value={f.monthly_rent} onChange={set("monthly_rent")} /></Field>
            <Field label="Household income (₦ / month)"><input type="number" value={f.income_monthly} onChange={set("income_monthly")} /></Field>
            <Field label="On-time payments, last 12"><input type="number" min="0" max="12" value={f.on_time_payments_12m} onChange={set("on_time_payments_12m")} /></Field>
            <Field label="Months as a tenant"><input type="number" min="0" value={f.tenancy_months} onChange={set("tenancy_months")} /></Field>
            <Field label="Mobile-money history"><select value={f.mobile_money} onChange={set("mobile_money", false)}><option value="verified">Verified, 12+ months</option><option value="partial">Partial</option><option value="none">None</option></select></Field>
            <Field label="Utility bills paid on time"><input type="number" step="0.05" min="0" max="1" value={f.utility_on_time} onChange={set("utility_on_time")} /></Field>
            <Field label="Deposit held (months)"><input type="number" step="0.5" min="0" value={f.deposit_months} onChange={set("deposit_months")} /></Field>
          </div>
          <button className="btn primary" disabled={busy || !w}>Score</button>
        </form>
      </Panel>
      <Panel title="Result">
        {!r ? <Empty title="Enter the applicant's details" /> : <>
          <div className="row"><span className="big num" style={{ fontSize: 40, fontWeight: 800 }}>{pct(r.probability, 0)}</span><Status s={r.band} /></div>
          <p className="muted">chance of missing or paying more than 7 days late on the next rent</p>
          {r.factors.map((x: any) => <div key={x.feature} className="meter" style={{ gridTemplateColumns: "1fr 1fr 70px" }}><span>{x.factor}</span>
            <div className="bar"><i style={{ width: `${Math.min(100, Math.abs(x.impact) * 300)}%`, background: x.impact > 0 ? "var(--alert)" : "var(--verdigris)" }} /></div>
            <span className="num" style={{ textAlign: "right" }}>{x.impact > 0 ? "+" : ""}{(x.impact * 100).toFixed(1)}</span></div>)}
          <ul className="checks" style={{ marginTop: 12 }}>{r.actions.map((a: any) => <li key={a.type}><Tag>{a.type}</Tag><span>{a.detail}</span></li>)}</ul>
        </>}
      </Panel>
    </div>
  );
}

function RiskModel({ canWrite: w }: { canWrite: boolean }) {
  const { data, reload } = useApi<any[]>("/api/m/rentrisk/model");
  const { busy, run } = useAction();
  const cur = data?.find((m) => m.active);
  return (
    <Panel title="Model" actions={w && <button className="btn" disabled={busy} onClick={() => run(() => api.post("/api/m/rentrisk/train"), "Model retrained and portfolio re-scored").then(reload)}>{busy ? "Training…" : "Retrain"}</button>}>
      {!cur ? <p className="muted">No model trained yet. Until there is enough history (6+ months of payments), scores use a calibrated rule-based model.</p> :
        <dl className="kv"><dt>Version</dt><dd>v{cur.version}, {ago(cur.created_at)}</dd><dt>Training snapshots</dt><dd>{num(cur.metrics.snapshots)} tenant-months, {pct(cur.metrics.default_rate)} defaulted</dd>
          <dt>AUC</dt><dd>{cur.metrics.auc} (0.5 = guessing, 1 = perfect)</dd><dt>Average precision</dt><dd>{cur.metrics.avg_precision}</dd><dt>Brier score</dt><dd>{cur.metrics.brier}</dd><dt>Engine</dt><dd>{cur.metrics.backend}</dd></dl>}
      <p className="small muted" style={{ marginTop: 12 }}>The model retrains automatically each night. Scores use only payment behaviour, income, mobile-money and utility history; protected characteristics are never inputs.</p>
    </Panel>
  );
}

// ================================================================== 5. Vacancy
export function VacancyPage() { return <ModuleGate id="vacancy"><Vacancy /></ModuleGate>; }
function Vacancy() {
  const { me } = useSession();
  const ov = useApi<any>("/api/m/vacancy/overview");
  const [alerts, setAlerts] = useState<any[] | null>(null);
  const { busy, run } = useAction();
  const [unit, setUnit] = useState<any>(null);
  const [filter, setFilter] = useState("");
  const d = ov.data;
  const w = canWrite(me!.role);
  return (
    <div className="stack">
      <PageHead title="Vacancy intelligence" sub="Utility and motion sensors tell you which units are really empty. Each one is matched to its lease, with a recommended next step."
        actions={w && <button className="btn primary" disabled={busy} onClick={async () => { const r: any = await run(() => api.post("/api/m/vacancy/assess")); if (r) { setAlerts(r.alerts); ov.reload(); } }}>{busy ? "Assessing…" : "Assess now"}</button>} />
      {d && <Figures items={[
        { v: num(d.total), l: "units monitored" },
        { v: pct(d.occupancy_rate), l: "occupancy" },
        { v: num(d.vacant), l: "vacant", flag: d.vacant > 0 },
        { v: num(d.suspected), l: "suspected vacant" },
        { v: money(d.monthly_rent_at_risk), l: "monthly rent not being earned", flag: d.monthly_rent_at_risk > 0 },
      ]} />}
      {alerts && alerts.length > 0 && <Panel title={`Actions from this assessment (${alerts.length})`} flush><table className="t"><tbody>
        {alerts.map((a, i) => <tr key={i}><td><b>{a.unit}</b><div className="small muted">{a.property}</div></td><td><Tag tone={a.type === "relist" || a.type === "unauthorised_use" ? "red" : "yellow"}>{a.type.replace("_", " ")}</Tag></td><td>{a.message}</td></tr>)}
      </tbody></table></Panel>}
      <Panel flush title={<div className="seg">{["", "vacant", "suspected_vacant", "occupied"].map((s) => <button key={s} aria-pressed={filter === s} onClick={() => setFilter(s)}>{s ? s.replace("_", " ") : "All"}</button>)}</div>}>
        {!d?.units.length ? <Empty title="No units with sensors yet">Register units and their meters through the API, or load sample data.</Empty> : <div className="scroll"><table className="t">
          <thead><tr><th>Unit</th><th>Zone</th><th>Lease</th><th>Occupancy</th><th className="n">Confidence</th><th>Recommendation</th><th className="n">Holding cost</th></tr></thead>
          <tbody>{d.units.filter((u: any) => !filter || u.occupancy === filter).map((u: any) => (
            <tr key={u.id} className="click" onClick={() => setUnit(u)}><td><b>{u.code}</b><div className="small muted">{u.property_name} · {u.use}</div></td><td>{u.zone}</td>
              <td className="small">{u.lease_end ? `${u.lease_active ? "ends" : "ended"} ${date(u.lease_end)}` : "no lease"}</td><td><Status s={u.occupancy} /></td>
              <td className="n">{pct(u.occupancy_confidence, 0)}</td><td className="small" style={{ maxWidth: 380 }}>{u.recommendation}</td><td className="n">{u.holding_cost_to_date ? money(u.holding_cost_to_date) : ""}</td></tr>
          ))}</tbody></table></div>}
      </Panel>
      {unit && <UnitModal unit={unit} onClose={() => setUnit(null)} />}
    </div>
  );
}

function UnitModal({ unit, onClose }: { unit: any; onClose: () => void }) {
  const { data } = useApi<any>(`/api/m/vacancy/units/${unit.id}/series`);
  const colors: Record<string, string> = { electricity_kwh: "var(--verdigris)", water_l: "var(--sky)", motion: "var(--beacon)" };
  return (
    <Modal wide title={`${unit.code} · ${unit.property_name}`} onClose={onClose}>
      <p><Status s={unit.occupancy} /> {unit.recommendation}</p>
      {!data ? <Loading /> : Object.entries(data.series).map(([k, pts]: any) => (
        <div key={k} style={{ marginTop: 14 }}><h3 style={{ marginBottom: 6 }}>{({ electricity_kwh: "Electricity, kWh per day", water_l: "Water, litres per day", motion: "Motion events per day" } as any)[k] || k}</h3>
          <LineChart height={160} series={[{ name: k, color: colors[k] || "var(--ink)", points: pts.map((p: any) => ({ x: p.date.slice(5), y: p.value })) }]} yFmt={(v) => v.toFixed(0)} /></div>
      ))}
      <p className="small muted" style={{ marginTop: 12 }}>Devices: {unit.sensors.map((s: any) => `${s.device_id} (${s.kind}, seen ${ago(s.last_seen_at)})`).join("; ")}</p>
    </Modal>
  );
}

// ================================================================== 6. Maintenance
export function MaintenancePage() { return <ModuleGate id="maintenance"><Maintenance /></ModuleGate>; }
function Maintenance() {
  const { me } = useSession();
  const b = useApi<any>("/api/m/maintenance/board");
  const [tab, setTab] = useState<"board" | "new" | "channels">("board");
  const [status, setStatus] = useState("open");
  const { run } = useAction();
  const [open, setOpen] = useState<any>(null);
  const d = b.data;
  const w = canWrite(me!.role) || me!.role === "field_agent";
  const rows = (d?.tickets || []).filter((t: any) => status === "all" || (status === "open" ? !["resolved", "closed"].includes(t.status) : status === "breached" ? t.breached && !["resolved", "closed"].includes(t.status) : t.status === status));
  return (
    <div className="stack">
      <PageHead title="Maintenance dispatch" sub="Complaints from WhatsApp, SMS, email and voice are classified by trade and urgency, sent to the right team, and tracked against SLA." />
      {d && <Figures items={[
        { v: num(d.open), l: "open tickets" },
        { v: num(d.breached_open), l: "past SLA", flag: d.breached_open > 0 },
        { v: d.sla_met_pct == null ? "–" : `${d.sla_met_pct}%`, l: "resolved within SLA" },
        { v: d.mean_hours_to_resolve == null ? "–" : `${d.mean_hours_to_resolve} h`, l: "average time to resolve" },
      ]} />}
      <Tabs tabs={[{ id: "board", label: "Tickets" }, ...(w ? [{ id: "new" as const, label: "Log a complaint" }] : []), { id: "channels", label: "Channels and teams" }]} value={tab} onChange={setTab} />
      {tab === "board" && <Panel flush title={<div className="seg">{["open", "breached", "new", "dispatched", "in_progress", "resolved", "all"].map((s) => <button key={s} aria-pressed={status === s} onClick={() => setStatus(s)}>{s.replace("_", " ")}</button>)}</div>}>
        {!rows.length ? <Empty title="No tickets here" /> : <div className="scroll"><table className="t">
          <thead><tr><th>#</th><th>Complaint</th><th>Trade</th><th>Priority</th><th>Team</th><th>Status</th><th>SLA</th></tr></thead>
          <tbody>{rows.map((t: any) => (
            <tr key={t.id} className="click" onClick={() => setOpen(t)}><td>{t.number}</td><td style={{ maxWidth: 380 }}>{t.text}<div className="small muted">{t.channel} · {t.unit_code} · {ago(t.created_at)}</div></td>
              <td>{t.category}<div className="small muted">{pct(t.category_confidence, 0)}</div></td><td><Status s={t.priority} /></td><td className="small">{t.team || "unassigned"}</td><td><Status s={t.status} /></td>
              <td className="small">{t.minutes_to_sla == null ? (t.breached ? <Tag tone="red">missed</Tag> : <Tag tone="green">met</Tag>) : t.minutes_to_sla < 0 ? <Tag tone="red">{Math.round(-t.minutes_to_sla / 60)} h over</Tag> : `${Math.round(t.minutes_to_sla / 60)} h left`}</td></tr>
          ))}</tbody></table></div>}
      </Panel>}
      {tab === "new" && <NewTicket onDone={() => { b.reload(); setTab("board"); }} />}
      {tab === "channels" && <Channels teams={d?.teams || []} reload={b.reload} canWrite={canWrite(me!.role)} />}
      {open && <Modal title={`Ticket ${open.number}`} onClose={() => setOpen(null)} wide footer={w && <>
        {open.status !== "in_progress" && !["resolved", "closed"].includes(open.status) && <button className="btn ghost" onClick={() => run(() => api.patch(`/api/m/maintenance/tickets/${open.id}`, { status: "in_progress" }), "Marked in progress").then(() => { setOpen(null); b.reload(); })}>Start work</button>}
        {!["resolved", "closed"].includes(open.status) && <button className="btn primary" onClick={() => run(() => api.patch(`/api/m/maintenance/tickets/${open.id}`, { status: "resolved" }), "Resolved").then(() => { setOpen(null); b.reload(); })}>Mark resolved</button>}</>}>
        <p style={{ fontSize: 16 }}>{open.text}</p>
        <div className="grid3">
          <Field label="Trade"><select disabled={!w} defaultValue={open.category} onChange={(e) => run(() => api.patch(`/api/m/maintenance/tickets/${open.id}`, { category: e.target.value }), "Re-categorised. The classifier learns from this.").then(b.reload)}>
            {["plumbing", "electrical", "hvac", "structural", "security", "pest", "cleaning", "appliance"].map((c) => <option key={c}>{c}</option>)}</select></Field>
          <Field label="Priority"><select disabled={!w} defaultValue={open.priority} onChange={(e) => run(() => api.patch(`/api/m/maintenance/tickets/${open.id}`, { priority: e.target.value }), "Priority changed").then(b.reload)}>
            {["P1", "P2", "P3", "P4"].map((c) => <option key={c}>{c}</option>)}</select></Field>
          <Field label="Team"><select disabled={!w} defaultValue={open.team_id || ""} onChange={(e) => run(() => api.patch(`/api/m/maintenance/tickets/${open.id}`, { team_id: e.target.value }), "Reassigned").then(b.reload)}>
            <option value="">Unassigned</option>{d.teams.map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
        </div>
        <h3 style={{ margin: "8px 0" }}>History</h3>
        <table className="t"><tbody>{open.history.map((h: any, i: number) => <tr key={i}><td className="muted small">{ago(h.at)}</td><td>{h.event}</td><td className="small">{h.team || h.by || ""} {h.note || ""}</td></tr>)}</tbody></table>
      </Modal>}
    </div>
  );
}

function NewTicket({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ text: "", channel: "web", reporter: "", unit_code: "" });
  const [preview, setPreview] = useState<any>(null);
  const { busy, run } = useAction();
  useEffect(() => {
    if (f.text.trim().length < 8) { setPreview(null); return; }
    const t = window.setTimeout(() => api.post("/api/m/maintenance/classify", { text: f.text }).then(setPreview).catch(() => {}), 350);
    return () => window.clearTimeout(t);
  }, [f.text]);
  return (
    <div className="cols wide-left">
      <Panel title="Complaint">
        <form onSubmit={async (e) => { e.preventDefault(); const r: any = await run(() => api.post("/api/m/maintenance/tickets", f)); if (r) { alert(`Ticket ${r.number}: ${r.category}, ${r.priority}, sent to ${r.team || "the unassigned queue"}`); onDone(); } }}>
          <Field label="What's wrong?" hint="Write it as the tenant said it. English and Pidgin both work."><textarea required value={f.text} onChange={(e) => setF({ ...f, text: e.target.value })} placeholder="No water since morning, pipe is leaking under the kitchen sink" /></Field>
          <div className="grid3">
            <Field label="Channel"><select value={f.channel} onChange={(e) => setF({ ...f, channel: e.target.value })}>{["web", "whatsapp", "sms", "email", "voice"].map((c) => <option key={c}>{c}</option>)}</select></Field>
            <Field label="Tenant phone"><input value={f.reporter} onChange={(e) => setF({ ...f, reporter: e.target.value })} placeholder="+234…" /></Field>
            <Field label="Unit"><input value={f.unit_code} onChange={(e) => setF({ ...f, unit_code: e.target.value })} /></Field>
          </div>
          <button className="btn primary" disabled={busy}>Create and dispatch</button>
        </form>
      </Panel>
      <Panel title="Live classification">
        {!preview ? <p className="muted">Start typing to see how the complaint will be routed.</p> : <>
          <div className="row"><h2 style={{ fontSize: 22 }}>{preview.category}</h2><Status s={preview.priority} /></div>
          <p className="muted small">{pct(preview.confidence, 0)} confident · respond within {preview.sla_hours} hours</p>
          {preview.alternatives.map((a: any) => <Meter key={a.category} label={a.category} value={a.confidence} fmt={(v) => pct(v, 0)} />)}
        </>}
      </Panel>
    </div>
  );
}

function Channels({ teams, reload, canWrite: w }: { teams: any[]; reload: () => void; canWrite: boolean }) {
  const { data } = useApi<any>("/api/m/maintenance/channels");
  const [t, setT] = useState({ name: "", trade: "plumbing", contact: "" });
  const { run } = useAction();
  return (
    <div className="cols">
      <Panel title="Intake channels">
        {data && <dl className="kv small" style={{ gridTemplateColumns: "130px 1fr" }}>
          <dt>WhatsApp / SMS</dt><dd><code>{data.whatsapp_sms_webhook}</code> <Copy text={data.whatsapp_sms_webhook} /></dd>
          <dt>Email</dt><dd><code>{data.email_webhook}</code></dd><dt>Voice transcripts</dt><dd><code>{data.voice_transcript_webhook}</code></dd></dl>}
        <p className="small muted" style={{ marginTop: 12 }}>{data?.notes} Tenants get an automatic reply with their ticket number and response time.</p>
      </Panel>
      <Panel title="Trade teams">
        <table className="t"><tbody>{teams.map((x) => <tr key={x.id}><td>{x.name}</td></tr>)}</tbody></table>
        {w && <form className="row" style={{ marginTop: 12 }} onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/m/maintenance/teams", t), "Team added"); setT({ ...t, name: "" }); reload(); }}>
          <input required placeholder="Team name" style={{ maxWidth: 200 }} value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} />
          <select style={{ maxWidth: 140 }} value={t.trade} onChange={(e) => setT({ ...t, trade: e.target.value })}>{["plumbing", "electrical", "hvac", "structural", "security", "pest", "cleaning", "appliance", "general"].map((c) => <option key={c}>{c}</option>)}</select>
          <input placeholder="Phone" style={{ maxWidth: 150 }} value={t.contact} onChange={(e) => setT({ ...t, contact: e.target.value })} />
          <button className="btn">Add</button></form>}
      </Panel>
    </div>
  );
}

// ================================================================== 8. Privacy
export function PrivacyPage() { return <ModuleGate id="privacy"><Privacy /></ModuleGate>; }
function Privacy() {
  const { me } = useSession();
  const cat = useApi<any>("/api/m/privacy/catalog");
  const [tab, setTab] = useState<"requests" | "consent" | "policy" | "tokens" | "mesh">("requests");
  const d = cat.data;
  const admin = can(me!.role, "admin");
  return (
    <div className="stack">
      <PageHead title="Privacy data mesh" sub="Personal data is tokenised at the edge, decisions to reveal it follow your policies and consents, and data-subject requests are handled within the 30-day window." />
      {d && <Figures items={[
        { v: num(d.vault.tokens), l: "personal values tokenised" },
        { v: num(d.vault.erased), l: "crypto-shredded on request" },
        { v: num(d.requests.filter((r: any) => r.status === "open").length), l: "open requests", flag: d.requests.some((r: any) => r.overdue) },
        { v: num(d.consents.length), l: "consent records" },
        { v: num(d.policies.filter((p: any) => p.enabled).length), l: "active policies" },
      ]} />}
      <Tabs tabs={[{ id: "requests", label: "Data-subject requests" }, { id: "consent", label: "Consent" }, { id: "policy", label: "Policy tester" }, { id: "tokens", label: "Tokens" }, { id: "mesh", label: "Domains and policies" }]} value={tab} onChange={setTab} />
      {d && tab === "requests" && <DSR rows={d.requests} reload={cat.reload} admin={admin} />}
      {d && tab === "consent" && <ConsentTab rows={d.consents} reload={cat.reload} />}
      {tab === "policy" && <PolicyTester />}
      {tab === "tokens" && <TokenTools />}
      {d && tab === "mesh" && <div className="cols">
        <Panel title="Data domains" flush><table className="t"><tbody>{d.domains.map((x: any) => <tr key={x.id}><td><b>{x.name}</b><div className="small muted">{x.description}</div></td>
          <td className="small">{x.products.map((p: any) => `${p.name}: ${p.fields.filter((f: any) => f.classification.includes("pii")).map((f: any) => f.name).join(", ") || "no PII"}`).join("; ")}</td></tr>)}</tbody></table></Panel>
        <Panel title="Policies (first match wins)" flush><table className="t"><tbody>{d.policies.map((p: any) => <tr key={p.id}><td className="n">{p.priority}</td><td><b>{p.name}</b><div className="small muted">
          {[p.rule.roles && `roles: ${p.rule.roles.join(", ")}`, p.rule.purposes && `purposes: ${p.rule.purposes.join(", ")}`, p.rule.classifications && `data: ${p.rule.classifications.join(", ")}`, p.rule.require_consent && "requires consent"].filter(Boolean).join(" · ")}</div></td>
          <td><Status s={p.effect} /></td></tr>)}</tbody></table></Panel>
      </div>}
    </div>
  );
}

function DSR({ rows, reload, admin }: { rows: any[]; reload: () => void; admin: boolean }) {
  const [f, setF] = useState({ kind: "access", identity: "" });
  const [show, setShow] = useState<any>(null);
  const { run } = useAction();
  return (
    <div className="stack">
      <Panel title="Log a request">
        <form className="row" onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/m/privacy/requests", f), "Request logged. Due in 30 days."); setF({ ...f, identity: "" }); reload(); }}>
          <select style={{ maxWidth: 180 }} value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })} aria-label="Type">{["access", "erasure", "rectification", "portability"].map((k) => <option key={k}>{k}</option>)}</select>
          <input required style={{ maxWidth: 300 }} placeholder="Phone, email or name of the person" value={f.identity} onChange={(e) => setF({ ...f, identity: e.target.value })} />
          <button className="btn primary">Log request</button>
        </form>
      </Panel>
      <Panel flush>{!rows.length ? <Empty title="No requests" /> : <table className="t">
        <thead><tr><th>Type</th><th>Subject</th><th>Opened</th><th>Due</th><th>Status</th><th /></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.id}><td><Tag>{r.kind}</Tag></td><td><code>{r.subject_token}</code></td><td>{date(r.created_at)}</td>
          <td>{r.overdue ? <Tag tone="red">overdue</Tag> : date(r.due_at)}</td><td><Status s={r.status} /></td>
          <td className="n">{r.status === "open" ? admin && <button className="btn sm primary" onClick={() => (r.kind !== "erasure" || confirm("Erase this person's personal data? This cannot be undone.")) && run(() => api.post(`/api/m/privacy/requests/${r.id}/fulfil`), "Request completed").then((x: any) => { setShow(x); reload(); })}>Fulfil</button>
            : <button className="btn sm ghost" onClick={() => setShow(r)}>Result</button>}</td></tr>)}</tbody></table>}</Panel>
      {show && <Modal wide title={`${show.kind} request result`} onClose={() => setShow(null)} footer={show.result?.export && <button className="btn" onClick={() => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(show.result.export, null, 2)], { type: "application/json" })); a.download = "data_subject_export.json"; a.click(); }}>Download export</button>}>
        <pre className="code">{JSON.stringify(show.result, null, 2)}</pre>
      </Modal>}
    </div>
  );
}

function ConsentTab({ rows, reload }: { rows: any[]; reload: () => void }) {
  const [f, setF] = useState({ identity: "", purpose: "marketing", granted: true, source: "web_form" });
  const { run } = useAction();
  return (
    <div className="cols wide-right">
      <Panel title="Record consent">
        <form onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/m/privacy/consents", f), f.granted ? "Consent recorded" : "Withdrawal recorded"); reload(); }}>
          <Field label="Person (phone, email or name)"><input required value={f.identity} onChange={(e) => setF({ ...f, identity: e.target.value })} /></Field>
          <div className="grid2">
            <Field label="Purpose"><select value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })}>{["marketing", "credit_scoring", "analytics", "operations", "data_sharing"].map((p) => <option key={p}>{p}</option>)}</select></Field>
            <Field label="Collected via"><select value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })}>{["web_form", "tenancy_form", "app", "whatsapp", "call_centre"].map((p) => <option key={p}>{p}</option>)}</select></Field>
          </div>
          <label className="check" style={{ marginBottom: 14 }}><input type="checkbox" checked={f.granted} onChange={(e) => setF({ ...f, granted: e.target.checked })} />Consent given (untick to record a withdrawal)</label>
          <button className="btn primary">Record</button>
        </form>
      </Panel>
      <Panel title="Recent consent events" flush><div className="scroll" style={{ maxHeight: 420 }}><table className="t"><tbody>{rows.map((c) => <tr key={c.id}><td><code>{c.subject_token.slice(0, 14)}…</code></td><td>{c.purpose}</td><td>{c.granted ? <Tag tone="green">granted</Tag> : <Tag tone="red">withdrawn</Tag>}</td><td className="small muted">{c.source} · {ago(c.at)}</td></tr>)}</tbody></table></div></Panel>
    </div>
  );
}

function PolicyTester() {
  const [f, setF] = useState({ role: "analyst", purpose: "analytics", classification: "pii", subject: "" });
  const [r, setR] = useState<any>(null);
  const { run } = useAction();
  return (
    <div className="cols">
      <Panel title="Would this access be allowed?">
        <form onSubmit={async (e) => { e.preventDefault(); setR(await run(() => api.post("/api/m/privacy/decide", f))); }}>
          <div className="grid2">
            <Field label="Role"><select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{["owner", "admin", "analyst", "viewer", "field_agent"].map((x) => <option key={x}>{x}</option>)}</select></Field>
            <Field label="Purpose"><select value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })}>{["operations", "support", "analytics", "credit_scoring", "marketing", "dsar"].map((x) => <option key={x}>{x}</option>)}</select></Field>
            <Field label="Data classification"><select value={f.classification} onChange={(e) => setF({ ...f, classification: e.target.value })}>{["public", "internal", "confidential", "pii", "sensitive_pii"].map((x) => <option key={x}>{x}</option>)}</select></Field>
            <Field label="Data subject (optional)" hint="Checks their consent for this purpose"><input value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} /></Field>
          </div>
          <button className="btn primary">Evaluate</button>
        </form>
      </Panel>
      <Panel title="Decision">{!r ? <Empty title="Choose a scenario" /> : <><div className="row"><Status s={r.effect} /><b>{r.policy}</b></div><p className="small muted" style={{ marginTop: 8 }}>Engine: {r.engine}. The same decision is logged every time personal data is revealed.</p></>}</Panel>
    </div>
  );
}

function TokenTools() {
  const [vals, setVals] = useState("+2348031234567\nngozi.eze@gmail.com");
  const [field, setField] = useState("phone");
  const [toks, setToks] = useState<string[]>([]);
  const [rev, setRev] = useState({ token: "", purpose: "operations" });
  const [out, setOut] = useState<any>(null);
  const { run } = useAction();
  return (
    <div className="cols">
      <Panel title="Tokenise">
        <Field label="Field"><select value={field} onChange={(e) => setField(e.target.value)}>{["phone", "email", "name", "owner_name", "account_ref"].map((x) => <option key={x}>{x}</option>)}</select></Field>
        <Field label="Values (one per line)"><textarea value={vals} onChange={(e) => setVals(e.target.value)} /></Field>
        <button className="btn" onClick={async () => { const r: any = await run(() => api.post("/api/m/privacy/tokenize", { field, values: vals.split("\n").filter(Boolean) })); if (r) setToks(r.tokens); }}>Tokenise</button>
        {toks.length > 0 && <table className="t" style={{ marginTop: 12 }}><tbody>{toks.map((t, i) => <tr key={i}><td className="small">{vals.split("\n").filter(Boolean)[i]}</td><td><code>{t}</code></td></tr>)}</tbody></table>}
        <p className="small muted" style={{ marginTop: 10 }}>Tokens keep the format (phones stay phone-shaped) and are the same every time, so tokenised datasets still join.</p>
      </Panel>
      <Panel title="Reveal a token">
        <Field label="Token"><input value={rev.token} onChange={(e) => setRev({ ...rev, token: e.target.value })} /></Field>
        <Field label="Purpose"><select value={rev.purpose} onChange={(e) => setRev({ ...rev, purpose: e.target.value })}>{["operations", "support", "analytics", "credit_scoring", "marketing", "dsar"].map((x) => <option key={x}>{x}</option>)}</select></Field>
        <button className="btn" onClick={async () => setOut(await run(() => api.post("/api/m/privacy/reveal", rev)))}>Reveal</button>
        {out && <div className={`note ${out.value ? "good" : "bad"}`} style={{ marginTop: 12 }}>{out.erased ? "Erased at the subject's request." : out.value ? <>Value: <b>{out.value}</b></> : "Not allowed."} <span className="small">({out.decision.effect}: {out.decision.policy})</span></div>}
      </Panel>
    </div>
  );
}

// ================================================================== 9. Field sync
export function SyncPage() { return <ModuleGate id="sync"><SyncStatus /></ModuleGate>; }
function SyncStatus() {
  const { data, reload } = useApi<any>("/api/m/sync/status");
  useEffect(() => { const t = window.setInterval(reload, 15000); return () => window.clearInterval(t); }, [reload]);
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Offline field sync" sub="Agents capture inspections, listings and complaints with no signal. Changes merge conflict-free (CRDT) whenever a device reconnects."
        actions={<Link className="btn primary" to="/field">Open the field app</Link>} />
      <Figures items={[
        { v: num(data.devices.length), l: "devices" },
        ...Object.entries(data.documents).map(([k, v]) => ({ v: num(v as number), l: k.replace("_", " ") })),
        { v: num(data.devices.reduce((a: number, d: any) => a + d.conflicts_resolved, 0)), l: "conflicts resolved automatically" },
      ]} />
      <div className="cols">
        <Panel title="Devices" flush><table className="t">
          <thead><tr><th>Device</th><th>Agent</th><th>Last push</th><th>Last pull</th><th className="n">Changes</th></tr></thead>
          <tbody>{data.devices.map((d: any) => <tr key={d.id}><td><code>{d.device_id}</code></td><td className="small">{d.user_email}</td><td className="muted">{ago(d.last_push_at)}</td><td className="muted">{ago(d.last_pull_at)}</td><td className="n">{num(d.pushed_ops)}</td></tr>)}</tbody></table></Panel>
        <Panel title="Latest field records" flush><div className="scroll" style={{ maxHeight: 420 }}><table className="t"><tbody>
          {data.recent.map((r: any) => <tr key={r.collection + r.id}><td><Tag>{r.collection}</Tag></td><td className="small">{r.data ? Object.entries(r.data).filter(([k]) => k !== "complete").slice(0, 4).map(([k, v]) => `${k}: ${v}`).join(" · ") : <i>deleted</i>}</td><td className="muted small">{ago(r.updated_at)}</td></tr>)}
        </tbody></table></div></Panel>
      </div>
    </div>
  );
}
