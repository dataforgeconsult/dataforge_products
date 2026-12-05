import React, { useMemo, useState } from "react";
import { ModuleGate, PageHead } from "../components/Shell";
import { BarList, Copy, Empty, ErrorNote, Field, Figures, LineChart, Loading, Modal, Panel, Status, Tabs, Tag, useAction, useApi } from "../components/ui";
import { ago, api, date, num, pct } from "../lib/api";
import { can, useSession } from "../lib/session";
import { fmt1, ngn, Upload, usd } from "./Console";

const wordify = (s: string) => s.replace(/_/g, " ");

/** Equirectangular projection of lat/lon points into an SVG box. */
function useProjection(points: [number, number][], W = 720, H = 360, pad = 24) {
  return useMemo(() => {
    const pts = points.filter((p) => p && p[0] !== null && p[1] !== null);
    if (!pts.length) return null;
    const lats = pts.map((p) => p[0]), lons = pts.map((p) => p[1]);
    const la0 = Math.min(...lats), la1 = Math.max(...lats), lo0 = Math.min(...lons), lo1 = Math.max(...lons);
    const k = Math.cos(((la0 + la1) / 2) * Math.PI / 180);
    const sx = (lo1 - lo0) * k || 0.01, sy = la1 - la0 || 0.01;
    const s = Math.min((W - 2 * pad) / sx, (H - 2 * pad) / sy);
    const ox = (W - sx * s) / 2, oy = (H - sy * s) / 2;
    return (lat: number, lon: number): [number, number] => [ox + (lon - lo0) * k * s, H - oy - (lat - la0) * s];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(points.slice(0, 4)), points.length, W, H, pad]);
}

// ================================================================== Flare-Guard
export function FlarePage() {
  return <ModuleGate id="flare"><Flare /></ModuleGate>;
}

function lastMonth() {
  const d = new Date();
  d.setDate(1);
  d.setMonth(d.getMonth() - 1);
  return d.toISOString().slice(0, 7);
}

function Flare() {
  const [tab, setTab] = useState<"overview" | "satellite" | "reports" | "credits" | "options">("overview");
  const ov = useApi<any>("/api/c/flare");
  return (
    <div className="stack">
      <PageHead title="Flare-Guard" sub="Metered flaring checked against satellite heat, intensity against the cap, penalties, regulator returns and carbon credits." />
      {ov.data && <Figures items={[{ v: `${num(ov.data.flared_mscf)} mscf`, l: `Flared in ${ov.data.period}` }, { v: usd(ov.data.penalty_usd), l: "Estimated penalty" },
        { v: pct(ov.data.utilisation_pct !== null ? ov.data.utilisation_pct / 100 : null, 1), l: "Gas utilised" },
        { v: num(ov.data.under_reported_days_30d), l: "Stack-days metered well under satellite (30 d)", flag: ov.data.under_reported_days_30d > 0 },
        { v: num(ov.data.unregistered_flares_30d), l: "Detections at no registered stack (30 d)", flag: ov.data.unregistered_flares_30d > 0 }]} />}
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "overview", label: "Flaring and penalties" }, { id: "satellite", label: "Satellite check" }, { id: "reports", label: "Regulator reports" },
        { id: "credits", label: "Carbon credits" }, { id: "options", label: "Utilisation options" }]} />
      {tab === "overview" && <FlareOverview />}
      {tab === "satellite" && <Satellite />}
      {tab === "reports" && <Reports />}
      {tab === "credits" && <Credits />}
      {tab === "options" && <Options />}
    </div>
  );
}

function FlareOverview() {
  const { me } = useSession();
  const [period, setPeriod] = useState(lastMonth());
  const trend = useApi<any[]>("/api/c/flare/trend");
  const mon = useApi<any[]>(`/api/c/flare/monthly?period=${period}`, [period]);
  return (
    <div className="stack">
      <Panel title="Daily flaring, all stacks (mscf)">
        {!trend.data ? <Loading /> : <LineChart series={[{ name: "Flared", color: "var(--accent)", points: trend.data.map((d) => ({ x: d.day.slice(5), y: d.flared })) }]} yFmt={(v) => num(v)} />}
      </Panel>
      <Panel title="By facility" actions={<input type="month" value={period} onChange={(e) => setPeriod(e.target.value)} aria-label="Month" style={{ width: 170 }} />} flush>
        {!mon.data ? <Loading /> : !mon.data.length ? <Empty title="No flaring recorded for that month" /> :
          <table className="t"><thead><tr><th>Facility</th><th className="n">Gas produced</th><th className="n">Flared</th><th className="n">Utilised</th><th className="n">Intensity (mscf/bbl)</th>
            <th className="n">Penalty</th><th className="n">Satellite vs meter</th><th className="n">tCO₂e</th></tr></thead>
            <tbody>{mon.data.map((m) => <tr key={m.facility_id}><td><b>{m.facility}</b><div className="small muted">{m.days} days</div></td><td className="n">{num(m.gas_produced_mscf)}</td>
              <td className="n">{num(m.flared_mscf)}</td><td className="n">{m.utilisation_pct !== null ? `${num(m.utilisation_pct, 1)}%` : "–"}</td>
              <td className="n"><span className={m.over_cap ? "prob hi" : ""}>{num(m.intensity_mscf_per_bbl, 3)}</span><div className="small muted">cap {m.cap}</div></td>
              <td className="n">{usd(m.penalty_usd)}<div className="small muted" title={m.penalty_basis}>${m.penalty_rate_usd}/mscf</div></td>
              <td className="n">{m.satellite_variance_pct !== null ? `${m.satellite_variance_pct > 0 ? "+" : ""}${num(m.satellite_variance_pct, 1)}%` : "–"}</td><td className="n">{num(m.tco2e)}</td></tr>)}</tbody></table>}
        <p className="small muted" style={{ padding: "10px 14px", margin: 0 }}>Default penalty rates follow the Flare Gas Regulations 2018 ($2.00/mscf at 10,000 bbl/d or more, $0.50 below). Check them against current NUPRC guidance; set your own rate in Settings.</p>
      </Panel>
      {can(me!.role, "analyst") && <Panel title="Load data"><div className="stack">
        <Upload path="/api/c/flare/flaring/upload" label="Daily metered flaring" onDone={() => { trend.reload(); mon.reload(); }} />
        <Upload path="/api/c/flare/satellite/upload" label="Satellite detections" />
      </div></Panel>}
    </div>
  );
}

function Satellite() {
  const { data } = useApi<any>("/api/c/flare/reconcile");
  if (!data) return <Loading label="Matching detections to stacks" />;
  return (
    <div className="stack">
      <div className="note">Each night-time detection within 1 km of a stack is converted to volume at <b>{data.factor_mscf_per_mw} mscf/d per MW</b> of radiant heat ({data.source}). A day is flagged when the meter shows under 60% of that estimate.</div>
      <Panel title={`Metered well under the satellite estimate (${data.under_reported.length} stack-days, ${num(data.under_reported_mscf)} mscf unaccounted for)`} flush>
        {!data.under_reported.length ? <Empty title="Meters agree with the satellite" /> :
          <table className="t"><thead><tr><th>Day</th><th>Stack</th><th>Facility</th><th className="n">Metered</th><th className="n">Satellite estimate</th><th className="n">Gap</th></tr></thead>
            <tbody>{data.under_reported.map((u: any) => <tr key={u.day + u.stack}><td>{u.day}</td><td><b>{u.stack}</b></td><td>{u.facility}</td><td className="n">{num(u.metered_mscf)}</td>
              <td className="n">{num(u.satellite_mscf)}</td><td className="n prob hi">{num(u.gap_mscf)}</td></tr>)}</tbody></table>}
      </Panel>
      <Panel title={`Flares at no registered stack (${data.unregistered.length})`} flush>
        {!data.unregistered.length ? <Empty title="Every detection matches a registered stack" /> :
          <table className="t"><thead><tr><th>Day</th><th>Location</th><th className="n">Radiant heat</th><th className="n">Estimated volume</th></tr></thead>
            <tbody>{data.unregistered.map((u: any, i: number) => <tr key={i}><td>{u.day}</td><td className="small">{u.lat.toFixed(4)}, {u.lon.toFixed(4)}</td><td className="n">{num(u.radiant_heat_mw, 1)} MW</td>
              <td className="n">{num(u.est_mscf)} mscf/d</td></tr>)}</tbody></table>}
      </Panel>
    </div>
  );
}

function Reports() {
  const { me } = useSession();
  const { data, reload } = useApi<any[]>("/api/c/flare/reports");
  const fac = useApi<any[]>("/api/c/facilities");
  const [f, setF] = useState({ facility_id: "", period: lastMonth() });
  const { busy, run } = useAction();
  const fields = (fac.data || []).filter((x) => x.kind === "field" || x.kind === "flow_station" || x.kind === "plant");
  const names = Object.fromEntries((fac.data || []).map((x) => [x.id, x.name]));
  return (
    <div className="stack">
      {can(me!.role, "analyst") && <Panel title="Prepare a monthly return">
        <div className="row">
          <select style={{ width: 240 }} value={f.facility_id} onChange={(e) => setF({ ...f, facility_id: e.target.value })} aria-label="Facility"><option value="">Choose a facility</option>
            {fields.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>
          <input type="month" style={{ width: 170 }} value={f.period} onChange={(e) => setF({ ...f, period: e.target.value })} aria-label="Month" />
          <button className="btn primary" disabled={busy || !f.facility_id} onClick={async () => { if (await run(() => api.post("/api/c/flare/reports", f), "Draft prepared")) reload(); }}>Prepare draft</button>
        </div>
        <p className="small muted" style={{ marginTop: 10 }}>The return's columns are a working template. Align them with the current NUPRC / NOSDRA format before filing.</p>
      </Panel>}
      <Panel flush>
        {!data ? <Loading /> : !data.length ? <Empty title="No returns yet" /> :
          <table className="t"><thead><tr><th>Facility</th><th>Month</th><th className="n">Flared</th><th className="n">Penalty</th><th>Status</th><th>Prepared</th><th /></tr></thead>
            <tbody>{data.map((r) => <tr key={r.id}><td><b>{names[r.facility_id] || r.payload.facility}</b></td><td>{r.period}</td><td className="n">{num(r.payload.flared_mscf)} mscf</td>
              <td className="n">{usd(r.payload.penalty_usd)}</td><td><Status s={r.status === "draft" ? "pending" : r.status === "approved" ? "verified" : "completed"} /> <span className="small">{r.status}</span></td>
              <td className="small">{date(r.generated_at)}<div className="muted">{r.generated_by}</div></td>
              <td className="n row" style={{ justifyContent: "flex-end" }}>
                <button className="btn sm ghost" onClick={() => api.download(`/api/c/flare/reports/${r.id}.csv`, undefined, `flare-${r.payload.code}-${r.period}.csv`)}>CSV</button>
                {can(me!.role, "admin") && r.status === "draft" && <button className="btn sm" disabled={busy} onClick={async () => { if (await run(() => api.post(`/api/c/flare/reports/${r.id}/status`, { status: "approved" }), "Approved")) reload(); }}>Approve</button>}
                {can(me!.role, "admin") && r.status === "approved" && <button className="btn sm" disabled={busy} onClick={async () => { if (await run(() => api.post(`/api/c/flare/reports/${r.id}/status`, { status: "submitted" }), "Marked as submitted")) reload(); }}>Mark submitted</button>}
              </td></tr>)}</tbody></table>}
      </Panel>
    </div>
  );
}

function Credits() {
  const { me } = useSession();
  const { data, reload } = useApi<any>("/api/c/flare/credits");
  const [act, setAct] = useState<any>(null);
  const [f, setF] = useState({ serial: "", price_usd: "", buyer: "" });
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const next: Record<string, [string, string][]> = { estimated: [["verify", "Mark verified"]], verified: [["issue", "Record issuance"]], issued: [["sell", "Record sale"], ["retire", "Retire"]], sold: [["retire", "Retire for buyer"]] };
  return (
    <div className="stack">
      <Figures items={[{ v: `${num(data.totals.estimated || 0)} t`, l: "Estimated, awaiting verification" }, { v: `${num((data.totals.verified || 0) + (data.totals.issued || 0))} t`, l: "Verified or issued, unsold" },
        { v: usd(data.value_unsold_usd), l: `At $${data.carbon_price_usd}/t` }, { v: `${num((data.totals.sold || 0) + (data.totals.retired || 0))} t`, l: "Sold or retired" }]} />
      <Panel flush title="Credits by vintage">
        {!data.credits.length ? <Empty title="No credits yet">Register a utilisation project; credits are estimated each month from avoided flaring against its baseline.</Empty> :
          <table className="t"><thead><tr><th>Project</th><th>Vintage</th><th className="n">tCO₂e</th><th>Status</th><th>Serial / buyer</th><th /></tr></thead>
            <tbody>{data.credits.map((c: any) => <tr key={c.id}><td>{c.project}</td><td>{c.vintage}</td><td className="n">{num(c.tco2e, 1)}</td><td><Status s={c.status === "estimated" ? "pending" : c.status === "retired" ? "closed" : c.status === "sold" ? "paid" : "verified"} /> <span className="small">{c.status}</span></td>
              <td className="small">{c.serial || "–"}{c.buyer ? <div className="muted">{c.buyer}{c.price_usd ? ` at $${c.price_usd}/t` : ""}</div> : null}</td>
              <td className="n">{can(me!.role, "analyst") && (next[c.status] || []).map(([a, l]) => <button key={a} className="btn sm ghost" style={{ marginLeft: 6 }} onClick={() => { setAct({ c, a, l }); setF({ serial: "", price_usd: "", buyer: c.buyer || "" }); }}>{l}</button>)}</td></tr>)}</tbody></table>}
        <p className="small muted" style={{ padding: "10px 14px", margin: 0 }}>Estimates use {data.factor_tco2e_per_mscf} tCO₂e per mscf of avoided flaring. The approved methodology sets the real factor; change it in Settings. Every step is written to the signed ledger.</p>
      </Panel>
      {act && <Modal title={`${act.l}: ${act.c.vintage}`} onClose={() => setAct(null)} footer={<button className="btn primary" disabled={busy} onClick={async () => {
        const body: any = { action: act.a, serial: f.serial, buyer: f.buyer };
        if (f.price_usd) body.price_usd = +f.price_usd;
        if (await run(() => api.post(`/api/c/flare/credits/${act.c.id}`, body), "Recorded on the ledger")) { setAct(null); reload(); }
      }}>{act.l}</button>}>
        <p>{num(act.c.tco2e, 1)} tCO₂e from {act.c.project}.</p>
        {act.a === "issue" && <Field label="Registry serial range"><input value={f.serial} onChange={(e) => setF({ ...f, serial: e.target.value })} /></Field>}
        {act.a === "sell" && <div className="grid2"><Field label="Price (USD per tonne)"><input type="number" value={f.price_usd} onChange={(e) => setF({ ...f, price_usd: e.target.value })} /></Field>
          <Field label="Buyer"><input value={f.buyer} onChange={(e) => setF({ ...f, buyer: e.target.value })} /></Field></div>}
        {act.a === "retire" && <Field label="Retired on behalf of"><input value={f.buyer} onChange={(e) => setF({ ...f, buyer: e.target.value })} /></Field>}
      </Modal>}
    </div>
  );
}

function Options() {
  const fac = useApi<any[]>("/api/c/facilities");
  const fields = (fac.data || []).filter((x) => x.kind !== "depot" && x.kind !== "network");
  const [fid, setFid] = useState("");
  const [gas, setGas] = useState(2.5);
  const [power, setPower] = useState(90);
  const id = fid || fields[0]?.id || "";
  const { data, error } = useApi<any>(id ? `/api/c/flare/options/${id}?gas_price_usd_mmbtu=${gas}&power_usd_mwh=${power}` : null, [id, gas, power]);
  return (
    <div className="stack">
      <div className="row">
        <select style={{ width: 240 }} value={id} onChange={(e) => setFid(e.target.value)} aria-label="Facility">{fields.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>
        <label className="row small">Gas (USD/MMBtu)<input type="number" step="0.1" style={{ width: 80 }} value={gas} onChange={(e) => setGas(+e.target.value || 0)} /></label>
        <label className="row small">Power (USD/MWh)<input type="number" style={{ width: 80 }} value={power} onChange={(e) => setPower(+e.target.value || 0)} /></label>
      </div>
      <ErrorNote error={error} />
      {!data ? <Loading /> : !data.options.length ? <Empty title={data.note} /> : <Panel title={`${data.facility}: ${num(data.flared_mscfd)} mscf/d flared on average over 90 days`} flush>
        <table className="t"><thead><tr><th>Option</th><th>Size</th><th className="n">Revenue / year</th><th className="n">Penalty avoided / year</th><th className="n">Capex range</th><th className="n">Payback</th><th className="n">Credits / year</th></tr></thead>
          <tbody>{data.options.map((o: any) => <tr key={o.option} style={o.viable ? undefined : { opacity: 0.55 }}><td><b>{o.option}</b><div className="small muted">{o.fit}{!o.viable ? `; needs ${num(o.min_mscfd)} mscf/d or more` : ""}</div></td>
            <td className="small">{o.size}</td><td className="n">{usd(o.revenue_usd_yr)}</td><td className="n">{usd(o.avoided_penalty_usd_yr)}</td><td className="n small">{usd(o.capex_usd[0])} to {usd(o.capex_usd[1])}</td>
            <td className="n">{o.payback_years !== null ? `${num(o.payback_years, 1)} yr` : "–"}</td><td className="n">{num(o.credits_tco2e_yr)} t</td></tr>)}</tbody></table>
        <p className="small muted" style={{ padding: "10px 14px", margin: 0 }}>{data.assumptions.note}</p>
      </Panel>}
    </div>
  );
}

// ================================================================== Sentinel-PIPE
export function SentinelPage() {
  return <ModuleGate id="sentinel"><Sentinel /></ModuleGate>;
}

function Sentinel() {
  const { me } = useSession();
  const [tab, setTab] = useState<"network" | "events" | "corrosion">("network");
  const ov = useApi<any>("/api/c/sentinel");
  const net = useApi<any>("/api/c/sentinel/network");
  const { busy, run } = useAction();
  return (
    <div className="stack">
      <PageHead title="Sentinel-PIPE" sub="Leaks from mass balance and pressure, third-party activity from fibre acoustics, and corrosion projected from inline inspection."
        actions={can(me!.role, "analyst") && <button className="btn primary" disabled={busy} onClick={async () => { await run(() => api.post("/api/c/sentinel/scan"), "Scan complete"); ov.reload(); net.reload(); }}>Scan now</button>} />
      {ov.data && <Figures items={[{ v: `${num(ov.data.km_monitored)} km`, l: "Monitored" }, { v: num(ov.data.open), l: "Open incidents", flag: ov.data.open > 0 },
        { v: ov.data.median_detection_min !== null ? `${fmt1(ov.data.median_detection_min)} min` : "–", l: "Median leak detection time" },
        { v: num(ov.data.interference_30d), l: "Third-party activity (30 d)" }, { v: num(ov.data.corrosion_forecasts), l: "Corrosion forecasts under 5 years" }]} />}
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "network", label: "Line view" }, { id: "events", label: "Incidents" }, { id: "corrosion", label: "Corrosion" }]} />
      {tab === "network" && (net.data ? <Network net={net.data} /> : <Loading />)}
      {tab === "events" && <PipeEvents onChange={() => { ov.reload(); net.reload(); }} />}
      {tab === "corrosion" && net.data && <Corrosion pipes={net.data.pipelines} />}
      {can(me!.role, "analyst") && tab !== "events" && <Panel title="Load data"><div className="stack">
        <Upload path="/api/c/sentinel/flow/upload" label="Station pressure and flow" />
        <Upload path="/api/c/sentinel/das/upload" label="DAS acoustic events" />
        <p className="small muted">Inline inspection runs upload per pipeline from the Corrosion tab. Live SCADA and DAS feeds connect as devices.</p>
      </div></Panel>}
    </div>
  );
}

function Network({ net }: { net: any }) {
  if (!net.pipelines.length) return <Empty title="No pipelines yet">Add a pipeline through the API or load sample data.</Empty>;
  return <div className="stack">{net.pipelines.map((p: any) => <LineStrip key={p.id} p={p} stations={net.stations.filter((s: any) => s.pipeline_id === p.id)} events={net.events.filter((e: any) => e.pipeline_id === p.id)} />)}</div>;
}

function LineStrip({ p, stations, events }: { p: any; stations: any[]; events: any[] }) {
  const trace = useApi<any>(`/api/c/sentinel/pipelines/${p.id}/trace?hours=6`);
  const W = 1000, L = p.length_km || 1, X = (km: number) => 30 + (km / L) * (W - 60);
  const [metric, setMetric] = useState<"p" | "q">("p");
  const colors = ["var(--primary)", "var(--ink)", "var(--sky)", "var(--faint)"];
  // labels that would collide drop to a second line
  const lastX = [-1e9, -1e9];
  const row: Record<string, number> = {};
  [...events].filter((e) => e.km !== null).sort((a, b) => a.km - b.km).forEach((e) => {
    const x = X(e.km);
    const r = x - lastX[0] >= 80 ? 0 : x - lastX[1] >= 80 ? 1 : 0;
    row[e.id] = r;
    lastX[r] = x;
  });
  return (
    <Panel title={<h3>{p.code} · {p.name}<span className="muted" style={{ fontWeight: 400 }}> · {num(p.length_km, 1)} km, {p.diameter_in}″ {p.product}</span></h3>}>
      <svg className="drawing" viewBox={`0 0 ${W} 146`} role="img" aria-label={`Line diagram of ${p.code}`}>
        <line className="pipe" x1={X(0)} x2={X(L)} y1={64} y2={64} />
        {Array.from({ length: Math.floor(L / 10) + 1 }, (_, i) => i * 10).map((km) => <g key={km}><line x1={X(km)} x2={X(km)} y1={74} y2={80} stroke="var(--faint)" /><text x={X(km)} y={94} textAnchor="middle">{km}</text></g>)}
        {stations.map((s) => <g key={s.id}><rect className="stn" x={X(s.km) - 8} y={56} width={16} height={16} />
          <text x={X(s.km)} y={24} textAnchor={s.km < 1 ? "start" : s.km > L - 1 ? "end" : "middle"} className="lbl">{s.code.replace(`${p.code}-`, "")}</text>
          <text x={X(s.km)} y={40} textAnchor={s.km < 1 ? "start" : s.km > L - 1 ? "end" : "middle"}>{s.pressure_bar !== null ? `${num(s.pressure_bar, 1)} bar · ${num(s.flow_m3h)} m³/h` : "no data"}</text></g>)}
        {events.map((e) => e.km !== null && <g key={e.id}>
          {e.kind === "leak" && <path className="ev-leak" d={`M${X(e.km)},${64 - 2} l-9,-16 h18 z`} />}
          {e.kind === "interference" && <path className="ev-int" d={`M${X(e.km)},${64 + 10} l-8,14 h16 z`} />}
          {e.kind === "corrosion" && <rect className="ev-cor" x={X(e.detail.from_km ?? e.km) - 2} y={57} width={Math.max(4, X(e.detail.to_km ?? e.km) - X(e.detail.from_km ?? e.km) + 4)} height={14} rx={2} />}
          <text x={X(e.km)} y={116 + 16 * (row[e.id] || 0)} textAnchor="middle" className="lbl" style={{ fill: e.kind === "interference" ? "var(--ink)" : "var(--alert)" }}>km {num(e.km, 1)}</text></g>)}
        <text x={W - 30} y={140} textAnchor="end">km</text>
      </svg>
      <div className="legend"><span><i style={{ background: "var(--alert)" }} />Probable leak</span><span><i style={{ background: "var(--ink)" }} />Third-party activity</span>
        <span><i style={{ border: "2px solid var(--alert)" }} />Corrosion forecast</span><span><i style={{ background: "var(--paper)", border: "1.5px solid var(--ink)" }} />Station</span></div>
      <hr />
      <div className="row between"><b className="small">Last 6 hours at each station</b>
        <div className="seg" role="group" aria-label="Measure"><button aria-pressed={metric === "p"} onClick={() => setMetric("p")}>Pressure (bar)</button><button aria-pressed={metric === "q"} onClick={() => setMetric("q")}>Flow (m³/h)</button></div></div>
      {!trace.data ? <Loading /> : <LineChart height={220} yFmt={(v) => num(v, metric === "p" ? 1 : 0)}
        series={trace.data.stations.filter((s: any) => s.points.length).map((s: any, i: number) => ({ name: s.code.replace(`${p.code}-`, ""), color: colors[i % colors.length],
          points: s.points.map((x: any) => ({ x: x.t.slice(11, 16), y: metric === "p" ? x.p : x.q })) }))} />}
    </Panel>
  );
}

function PipeEvents({ onChange }: { onChange: () => void }) {
  const { me } = useSession();
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("open");
  const { data, reload } = useApi<any[]>(`/api/c/sentinel/events?kind=${kind}&status=${status}`, [kind, status]);
  const [sel, setSel] = useState<any>(null);
  const [note, setNote] = useState("");
  const { busy, run } = useAction();
  async function set(s: string) {
    if (await run(() => api.post(`/api/c/sentinel/events/${sel.id}`, { status: s, note }), "Incident updated")) { setSel(null); setNote(""); reload(); onChange(); }
  }
  return (
    <>
      <div className="row">
        <select style={{ width: 200 }} value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Kind"><option value="">All kinds</option><option value="leak">Leaks</option><option value="interference">Third-party activity</option><option value="corrosion">Corrosion</option></select>
        <select style={{ width: 200 }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="open">Open and dispatched</option><option value="">All</option><option value="confirmed">Confirmed</option><option value="false_alarm">False alarms</option><option value="resolved">Resolved</option></select>
      </div>
      <Panel flush>
        {!data ? <Loading /> : !data.length ? <Empty title="No incidents here" /> :
          <table className="t"><thead><tr><th>Incident</th><th>Line</th><th className="n">km</th><th>Evidence</th><th className="n">Confidence</th><th>Detected</th><th>Status</th></tr></thead>
            <tbody>{data.map((e) => <tr key={e.id} className="click" onClick={() => setSel(e)}><td><Tag tone={e.kind === "leak" ? "red" : e.kind === "corrosion" ? "yellow" : undefined}>{e.kind}</Tag><div style={{ marginTop: 4 }}>{e.title}</div></td>
              <td>{e.pipeline}</td><td className="n">{num(e.km, 1)}</td>
              <td className="small">{e.kind === "leak" ? `${e.detail.imbalance_pct}% imbalance, ${e.detail.lost_m3h} m³/h lost; pressure down ${e.detail.dp_up_bar} / ${e.detail.dp_down_bar} bar; found in ${e.detail.detection_minutes} min; ±${e.detail.location_uncertainty_km} km`
                : e.kind === "interference" ? `${e.detail.events} acoustic events over ${e.detail.window_min} min (${Object.entries(e.detail.classes || {}).map(([k, v]) => `${v} ${k}`).join(", ")})`
                : e.detail.rate_mm_yr !== undefined ? `Wall ${e.detail.wall_mm} mm losing ${e.detail.rate_mm_yr} mm/yr; ${e.detail.years_left} years to minimum` : e.note}</td>
              <td className="n">{pct(e.confidence, 0)}</td><td className="small">{date(e.detected_at)}<div className="muted">{ago(e.detected_at)}</div></td><td><Status s={e.status} /></td></tr>)}</tbody></table>}
      </Panel>
      {sel && <Modal title={sel.title} onClose={() => setSel(null)} footer={can(me!.role, "analyst") ? <>
        {sel.status === "open" && <button className="btn" disabled={busy} onClick={() => set("dispatched")}>Crew dispatched</button>}
        <button className="btn ghost" disabled={busy} onClick={() => set("false_alarm")}>False alarm</button>
        <button className="btn danger" disabled={busy} onClick={() => set("confirmed")}>Confirmed</button>
        <button className="btn primary" disabled={busy} onClick={() => set("resolved")}>Resolved</button></> : undefined}>
        <dl className="kv">
          <dt>Where</dt><dd>{sel.pipeline} km {num(sel.km, 2)}{sel.lat ? ` · ${sel.lat.toFixed(5)}, ${sel.lon.toFixed(5)}` : ""}</dd>
          <dt>Started</dt><dd>{new Date(sel.started_at).toLocaleString()}</dd>
          <dt>Detected</dt><dd>{new Date(sel.detected_at).toLocaleString()}</dd>
          <dt>Status</dt><dd><Status s={sel.status} /></dd>
          {sel.note && <><dt>Notes</dt><dd style={{ whiteSpace: "pre-wrap" }}>{sel.note}</dd></>}
        </dl>
        {sel.lat && <p className="small" style={{ marginTop: 12 }}><a href={`https://www.google.com/maps?q=${sel.lat},${sel.lon}`} target="_blank" rel="noreferrer">Open the location in maps</a></p>}
        {can(me!.role, "analyst") && <Field label="Note"><textarea value={note} onChange={(e) => setNote(e.target.value)} /></Field>}
      </Modal>}
    </>
  );
}

function Corrosion({ pipes }: { pipes: any[] }) {
  const { me } = useSession();
  const [pid, setPid] = useState(pipes[0]?.id || "");
  const [run, setRun] = useState(new Date().toISOString().slice(0, 10));
  const p = pipes.find((x) => x.id === pid);
  const { data, reload } = useApi<any[]>(pid ? `/api/c/sentinel/pipelines/${pid}/corrosion` : null, [pid]);
  if (!pipes.length) return <Empty title="No pipelines yet" />;
  const worst = (data || []).filter((b) => b.years_left !== null && b.years_left < 10).sort((a, b) => a.years_left - b.years_left).slice(0, 15);
  return (
    <div className="stack">
      <div className="row"><select style={{ width: 260 }} value={pid} onChange={(e) => setPid(e.target.value)} aria-label="Pipeline">{pipes.map((x) => <option key={x.id} value={x.id}>{x.code} · {x.name}</option>)}</select></div>
      {!data ? <Loading /> : !data.length ? <Empty title="Needs two inline inspection runs">Upload at least two runs to project wall loss.</Empty> : <>
        <Panel title={`Remaining wall along ${p?.code} (mm), latest run`}>
          <LineChart height={220} yFmt={(v) => num(v, 1)} series={[{ name: "Wall", color: "var(--primary)", points: data.filter((_, i) => i % 3 === 0).map((b) => ({ x: `${num(b.km, 1)}`, y: b.wall_mm })) },
            { name: "Minimum allowed", color: "var(--alert)", points: data.filter((_, i) => i % 3 === 0).map((b) => ({ x: `${num(b.km, 1)}`, y: p?.min_wall_mm ?? 0 })) }]} />
        </Panel>
        <Panel title="Fastest-thinning sections" flush>
          <table className="t"><thead><tr><th className="n">km</th><th className="n">Wall now</th><th className="n">Loss</th><th className="n">Rate</th><th className="n">Years to minimum</th><th className="n">Year</th></tr></thead>
            <tbody>{worst.map((b) => <tr key={b.km}><td className="n"><b>{num(b.km, 1)}</b></td><td className="n">{num(b.wall_mm, 2)} mm</td><td className="n">{num(b.loss_pct, 1)}%</td><td className="n">{num(b.rate_mm_yr, 2)} mm/yr</td>
              <td className={`n ${b.years_left < 5 ? "prob hi" : ""}`}>{num(b.years_left, 1)}</td><td className="n">{b.reach_min_year}</td></tr>)}</tbody></table>
        </Panel></>}
      {can(me!.role, "analyst") && p && <Panel title="Add an inline inspection run">
        <div className="row"><label className="row small">Run date<input type="date" style={{ width: 170 }} value={run} onChange={(e) => setRun(e.target.value)} /></label>
          <Upload path="/api/c/sentinel/ili/upload" label="Wall readings (km, wall_mm)" extra={{ pipeline: p.code, run_date: run }} onDone={() => reload()} /></div>
      </Panel>}
    </div>
  );
}

// ================================================================== Fuel-Chain
export function FuelPage() {
  return <ModuleGate id="fuelchain"><Fuel /></ModuleGate>;
}

const FLAG_TEXT: Record<string, string> = { route_deviation: "Off route", unplanned_stop: "Unplanned stop", valve_open: "Valve opened en route", short_delivery: "Short delivery", tracker_gap: "Tracker gap" };

function Fuel() {
  const { me } = useSession();
  const [tab, setTab] = useState<"trips" | "ledger" | "routes">("trips");
  const ov = useApi<any>("/api/c/fuel");
  const [status, setStatus] = useState("");
  const trips = useApi<any[]>(`/api/c/fuel/trips?status=${status}`, [status]);
  const fleet = useApi<any>("/api/c/fuel/fleet");
  const [sel, setSel] = useState<string | null>(null);
  const [load, setLoad] = useState(false);
  const reload = () => { ov.reload(); trips.reload(); };
  return (
    <div className="stack">
      <PageHead title="Fuel-Chain" sub="Every tanker trip from depot to station, checked against its route and settled on arrival, with a signed record anyone can verify."
        actions={can(me!.role, "analyst") && tab === "trips" && <button className="btn primary" onClick={() => setLoad(true)}>Record a loading</button>} />
      {ov.data && <Figures items={[{ v: num(ov.data.trips_30d), l: "Trips, 30 days" }, { v: <span className="live">{num(ov.data.in_transit)}</span>, l: "In transit now" },
        { v: ov.data.auto_settled_pct !== null ? `${num(ov.data.auto_settled_pct, 1)}%` : "–", l: "Settled without anyone touching them" },
        { v: num(ov.data.disputed), l: "Disputed", flag: ov.data.disputed > 0 }, { v: usd(ov.data.shortfall_value_usd), l: "Shortfall beyond tolerance" }]} />}
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "trips", label: "Trips" }, { id: "ledger", label: "Signed ledger" }, { id: "routes", label: "Plan deliveries" }]} />
      {tab === "trips" && <>
        <div className="row"><select style={{ width: 200 }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">All trips</option><option value="in_transit">In transit</option><option value="disputed">Disputed</option><option value="settled">Settled</option></select></div>
        <Panel flush>
          {!trips.data ? <Loading /> : !trips.data.length ? <Empty title="No trips yet" /> :
            <div className="scroll"><table className="t"><thead><tr><th>Trip</th><th>Tanker</th><th>From → to</th><th className="n">Loaded</th><th className="n">Received</th><th>Checks</th><th>Status</th></tr></thead>
              <tbody>{trips.data.map((t) => <tr key={t.id} className="click" onClick={() => setSel(t.code)}><td><b>{t.code}</b><div className="small muted">{date(t.loaded_at)}</div></td><td>{t.tanker}</td>
                <td className="small">{t.depot} → {t.station}<div className="muted">{t.product} · {num(t.planned_km)} km planned</div></td><td className="n">{num(t.loaded_l)} L</td>
                <td className="n">{t.delivered_l !== null ? `${num(t.delivered_l)} L` : "–"}{t.settlement?.variance_pct !== undefined && <div className={`small ${t.status === "disputed" ? "prob hi" : "muted"}`}>{num(t.settlement.variance_pct, 2)}%</div>}</td>
                <td><div className="flagchips">{(t.flags || []).map((f: any, i: number) => <Tag key={i} tone={f.code === "tracker_gap" ? "blue" : "red"}>{FLAG_TEXT[f.code]}</Tag>)}</div></td>
                <td>{t.status === "in_transit" ? <span className="live">in transit</span> : <Status s={t.status} />}</td></tr>)}</tbody></table></div>}
        </Panel>
        {can(me!.role, "analyst") && <Panel title="Load data"><div className="stack">
          <Upload path="/api/c/fuel/gps/upload" label="Tracker pings" />
          <Upload path="/api/c/fuel/stations/upload" label="Retail stations" onDone={() => fleet.reload()} />
          <Upload path="/api/c/fuel/tankers/upload" label="Tanker fleet" onDone={() => fleet.reload()} />
        </div></Panel>}
      </>}
      {tab === "ledger" && <Ledger />}
      {tab === "routes" && fleet.data && <Routes fleet={fleet.data} />}
      {sel && <TripModal code={sel} onClose={() => setSel(null)} onChange={reload} />}
      {load && fleet.data && <LoadModal fleet={fleet.data} onClose={() => setLoad(false)} onDone={() => { setLoad(false); reload(); }} />}
    </div>
  );
}

function LoadModal({ fleet, onClose, onDone }: { fleet: any; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ tanker: fleet.tankers[0]?.code || "", depot: fleet.depots[0]?.code || "", station: fleet.stations[0]?.code || "", product: "PMS", litres: 33000 });
  const { busy, run } = useAction();
  return (
    <Modal title="Record a loading" onClose={onClose} footer={<button className="btn primary" disabled={busy} onClick={async () => { if (await run(() => api.post("/api/c/fuel/trips", f), "Trip started and written to the ledger")) onDone(); }}>Start trip</button>}>
      <div className="grid2">
        <Field label="Tanker"><select value={f.tanker} onChange={(e) => setF({ ...f, tanker: e.target.value })}>{fleet.tankers.map((t: any) => <option key={t.code} value={t.code}>{t.code} · {t.plate} ({num(t.capacity_l)} L)</option>)}</select></Field>
        <Field label="Product"><select value={f.product} onChange={(e) => setF({ ...f, product: e.target.value })}>{["PMS", "AGO", "DPK"].map((p) => <option key={p}>{p}</option>)}</select></Field>
        <Field label="Depot"><select value={f.depot} onChange={(e) => setF({ ...f, depot: e.target.value })}>{fleet.depots.map((d: any) => <option key={d.code} value={d.code}>{d.name}</option>)}</select></Field>
        <Field label="Station"><select value={f.station} onChange={(e) => setF({ ...f, station: e.target.value })}>{fleet.stations.map((s: any) => <option key={s.code} value={s.code}>{s.name}, {s.city}</option>)}</select></Field>
      </div>
      <Field label="Litres loaded (metered at the gantry)"><input type="number" value={f.litres} onChange={(e) => setF({ ...f, litres: +e.target.value })} /></Field>
    </Modal>
  );
}

function TripModal({ code, onClose, onChange }: { code: string; onClose: () => void; onChange: () => void }) {
  const { me } = useSession();
  const { data, reload } = useApi<any>(`/api/c/fuel/trips/${code}`);
  const [recv, setRecv] = useState("");
  const [outcome, setOutcome] = useState({ outcome: "carrier_liable", note: "" });
  const { busy, run } = useAction();
  const pts: [number, number][] = data ? [...data.planned_route.map((p: number[]) => [p[0], p[1]]), ...data.pings.map((p: any[]) => [p[0], p[1]])] : [];
  const P = useProjection(pts, 720, 340);
  const path = (arr: [number, number][]) => P ? arr.map((p, i) => { const [x, y] = P(p[0], p[1]); return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`; }).join("") : "";
  return (
    <Modal wide title={`Trip ${code}`} onClose={onClose}>
      {!data || !P ? <Loading /> : <div className="stack">
        <div className="mapbox">
          <svg className="drawing" viewBox="0 0 720 340" role="img" aria-label="Planned route and the tanker's track">
            <path className="route" d={path(data.planned_route.map((p: number[]) => [p[0], p[1]]))} />
            <path className="track" d={path(data.pings.map((p: any[]) => [p[0], p[1]]))} />
            {data.pings.filter((p: any[]) => p[3]).map((p: any[], i: number) => { const [x, y] = P(p[0], p[1]); return <circle key={i} className="valve" cx={x} cy={y} r={4.5} />; })}
            {(() => {
              // flags at the same spot share one marker, with their names stacked beside it
              const spots: { x: number; y: number; names: string[] }[] = [];
              (data.flags || []).filter((f: any) => f.lat).forEach((f: any) => {
                const [x, y] = P(f.lat, f.lon);
                const hit = spots.find((s) => Math.hypot(s.x - x, s.y - y) < 14);
                if (hit) hit.names.push(FLAG_TEXT[f.code]); else spots.push({ x, y, names: [FLAG_TEXT[f.code]] });
              });
              return spots.map((s, i) => <g key={i}><circle className="flag" cx={s.x} cy={s.y} r={7} />
                {s.names.map((nm, j) => <text key={nm} x={s.x + (s.x > 560 ? -12 : 12)} y={s.y + 4 + (j - (s.names.length - 1) / 2) * 15} textAnchor={s.x > 560 ? "end" : "start"} className="lbl" style={{ fill: "var(--alert)", paintOrder: "stroke", stroke: "#f5f7f6", strokeWidth: 4 }}>{nm}</text>)}</g>);
            })()}
            {(() => { const [x, y] = P(data.depot.lat, data.depot.lon); return <g><rect className="stn" x={x - 7} y={y - 7} width={14} height={14} /><text x={x + 10} y={y - 8} className="lbl">{data.depot.name}</text></g>; })()}
            {(() => { const [x, y] = P(data.station.lat, data.station.lon); return <g><circle className="stn" cx={x} cy={y} r={7} /><text x={x + 10} y={y + 16} className="lbl">{data.station.name}</text></g>; })()}
          </svg>
        </div>
        <div className="legend"><span><i style={{ borderTop: "2px dashed var(--primary)", height: 0, borderRadius: 0 }} />Planned route</span><span><i style={{ background: "var(--ink)", height: 2 }} />Tracker</span>
          <span><i style={{ background: "var(--accent)", borderRadius: "50%" }} />Valve open</span><span><i style={{ background: "var(--alert)", borderRadius: "50%" }} />Check failed</span></div>
        <div className="cols">
          <dl className="kv">
            <dt>Tanker</dt><dd>{data.tanker} · {data.tanker_plate}<div className="small muted">{data.carrier}</div></dd>
            <dt>Loaded</dt><dd>{num(data.loaded_l)} L {data.product}, {new Date(data.loaded_at).toLocaleString()}</dd>
            <dt>Received</dt><dd>{data.delivered_l !== null ? `${num(data.delivered_l)} L, ${new Date(data.delivered_at).toLocaleString()}` : "Not yet"}</dd>
            <dt>Distance</dt><dd>{num(data.km_driven, 1)} km driven, {num(data.planned_km, 1)} km planned</dd>
            {data.settlement?.variance_l !== undefined && <><dt>Variance</dt><dd>{num(data.settlement.variance_l)} L ({num(data.settlement.variance_pct, 2)}%), tolerance {data.settlement.tolerance_pct}%</dd>
              <dt>Theft risk</dt><dd>{data.settlement.theft_risk} of 100</dd></>}
          </dl>
          <div>
            {(data.flags || []).length ? <ul className="checks">{data.flags.map((f: any, i: number) => <li key={i}><span className="mark n">✕</span><span><b>{FLAG_TEXT[f.code]}</b><br /><span className="small muted">{f.detail}</span></span></li>)}</ul>
              : data.status !== "in_transit" ? <ul className="checks"><li><span className="mark y">✓</span>Route, stops, valve and volume all within limits</li></ul> : null}
          </div>
        </div>
        <Panel title="Ledger entries" flush>
          <table className="t"><tbody>{data.ledger.map((e: any) => <tr key={e.id}><td className="n" style={{ width: 60 }}>#{e.seq}</td><td>{e.kind}</td><td className="small"><code>{e.hash.slice(0, 16)}…</code></td><td className="small">{new Date(e.created_at).toLocaleString()}</td></tr>)}</tbody></table>
        </Panel>
        {can(me!.role, "analyst") && data.status === "in_transit" && <div className="row"><input type="number" style={{ width: 200 }} placeholder="Litres received" value={recv} onChange={(e) => setRecv(e.target.value)} aria-label="Litres received" />
          <button className="btn primary" disabled={busy || !recv} onClick={async () => { if (await run(() => api.post(`/api/c/fuel/trips/${code}/deliver`, { received_l: +recv }), "Delivery recorded")) { reload(); onChange(); } }}>Record delivery</button></div>}
        {can(me!.role, "analyst") && data.status === "disputed" && <div className="row">
          <select style={{ width: 220 }} value={outcome.outcome} onChange={(e) => setOutcome({ ...outcome, outcome: e.target.value })} aria-label="Outcome"><option value="carrier_liable">Carrier liable</option><option value="accepted_shortage">Shortage accepted</option><option value="measurement_error">Measurement error</option></select>
          <input style={{ maxWidth: 320 }} placeholder="Note" value={outcome.note} onChange={(e) => setOutcome({ ...outcome, note: e.target.value })} />
          <button className="btn" disabled={busy} onClick={async () => { if (await run(() => api.post(`/api/c/fuel/trips/${code}/resolve`, outcome), "Dispute resolved on the ledger")) { reload(); onChange(); } }}>Resolve dispute</button></div>}
      </div>}
    </Modal>
  );
}

function Ledger() {
  const { me } = useSession();
  const { data } = useApi<any>("/api/c/fuel/ledger");
  const [v, setV] = useState<any>(null);
  const { busy, run } = useAction();
  return (
    <div className="stack">
      <Panel title="Check the chain">
        <p className="muted">Each entry contains the hash of the one before and is signed with your organisation's Ed25519 key. Changing any past entry breaks every hash after it.</p>
        <div className="row">
          <button className="btn primary" disabled={busy} onClick={async () => setV(await run(() => api.get("/api/c/fuel/ledger/verify")))}>Verify every entry</button>
          <button className="btn ghost" onClick={() => api.download("/api/c/fuel/ledger/export.json", undefined, "ledger.json")}>Export with public key</button>
        </div>
        {v && <div className={`note ${v.valid ? "good" : "bad"}`} style={{ marginTop: 14 }}>{v.valid ? `All ${num(v.entries)} entries verified. Head ${v.head.slice(0, 20)}…` : `The chain breaks at entry #${v.broken_at}. Entries from there on cannot be trusted.`}</div>}
        {data && <dl className="kv" style={{ marginTop: 14 }}><dt>Public key</dt><dd><code>{data.public_key}</code> <Copy text={data.public_key} /></dd>
          <dt>Public check</dt><dd><code>{`${location.origin}/api/public/${me!.org!.slug}/ledger`}</code></dd></dl>}
      </Panel>
      <Panel flush title="Latest entries">
        {!data ? <Loading /> : <div className="scroll"><table className="t"><thead><tr><th className="n">#</th><th>Event</th><th>Reference</th><th>Details</th><th>Hash</th><th>When</th></tr></thead>
          <tbody>{data.entries.map((e: any) => <tr key={e.id}><td className="n">{e.seq}</td><td>{e.kind}</td><td><b>{e.ref}</b></td>
            <td className="small">{Object.entries(e.payload).filter(([k]) => !["flags"].includes(k)).slice(0, 4).map(([k, val]) => `${wordify(k)} ${typeof val === "number" ? num(val as number) : String(val)}`).join(" · ")}</td>
            <td className="small"><code>{e.hash.slice(0, 12)}…</code></td><td className="small">{ago(e.created_at)}</td></tr>)}</tbody></table></div>}
      </Panel>
    </div>
  );
}

function Routes({ fleet }: { fleet: any }) {
  const [depot, setDepot] = useState(fleet.depots[0]?.code || "");
  const [cap, setCap] = useState(33000);
  const [demand, setDemand] = useState<Record<string, number>>({});
  const [res, setRes] = useState<any>(null);
  const { busy, run } = useAction();
  const dep = fleet.depots.find((d: any) => d.code === depot);
  const near = fleet.stations.filter((s: any) => dep && Math.abs(s.lat - dep.lat) < 1.2);
  const P = useProjection(res ? [[res.depot.lat, res.depot.lon], ...res.runs.flatMap((r: any) => r.stops.map((s: any) => [s.lat, s.lon]))] : [], 720, 380);
  const runColors = ["var(--primary)", "var(--ink)", "var(--sky)", "var(--alert)", "var(--good)", "var(--faint)"];
  return (
    <div className="cols wide-right">
      <Panel title="Orders to deliver">
        <div className="row" style={{ marginBottom: 12 }}>
          <select style={{ width: 180 }} value={depot} onChange={(e) => { setDepot(e.target.value); setRes(null); }} aria-label="Depot">{fleet.depots.map((d: any) => <option key={d.code} value={d.code}>{d.name}</option>)}</select>
          <label className="row small">Tanker (L)<input type="number" style={{ width: 100 }} value={cap} onChange={(e) => setCap(+e.target.value)} /></label>
        </div>
        <div className="scroll" style={{ maxHeight: 380 }}><table className="t"><tbody>{near.map((s: any) => <tr key={s.code}><td>{s.name}<div className="small muted">{s.city}</div></td>
          <td className="n"><input type="number" step="1000" style={{ width: 110 }} value={demand[s.code] ?? ""} placeholder="0" aria-label={`Litres for ${s.name}`} onChange={(e) => setDemand({ ...demand, [s.code]: +e.target.value })} /></td></tr>)}</tbody></table></div>
        <div className="row" style={{ marginTop: 12 }}>
          <button className="btn ghost sm" onClick={() => setDemand(Object.fromEntries(near.map((s: any) => [s.code, 12000])))}>12,000 L each</button>
          <button className="btn primary" disabled={busy || !Object.values(demand).some((v) => v > 0)} onClick={async () => setRes(await run(() => api.post("/api/c/fuel/optimise", { depot, demand: Object.fromEntries(Object.entries(demand).filter(([, v]) => v > 0)), capacity_l: cap })))}>Plan runs</button>
        </div>
      </Panel>
      <Panel title={res ? `${res.tankers_needed} tanker runs, ${num(res.km)} km (${num(res.saving_pct, 1)}% less than one trip per station)` : "Runs"}>
        {!res || !P ? <p className="muted">Enter litres per station and plan the runs. Stations are grouped into full loads around the depot, then each run is ordered to keep kilometres down.</p> : <>
          <svg className="drawing" viewBox="0 0 720 380" role="img" aria-label="Planned delivery runs">
            {res.runs.map((r: any, i: number) => { const pts = [[res.depot.lat, res.depot.lon], ...r.stops.map((s: any) => [s.lat, s.lon]), [res.depot.lat, res.depot.lon]].map((p) => P(p[0], p[1]));
              return <g key={i}><path d={pts.map((p, j) => `${j ? "L" : "M"}${p[0]},${p[1]}`).join("")} fill="none" stroke={runColors[i % runColors.length]} strokeWidth={2} />
                {r.stops.map((s: any) => { const [x, y] = P(s.lat, s.lon); return <g key={s.code}><circle className="stn" cx={x} cy={y} r={5} /><text x={x + 8} y={y + 4}>{s.name.replace(" station", "")}</text></g>; })}</g>; })}
            {(() => { const [x, y] = P(res.depot.lat, res.depot.lon); return <rect className="stn" x={x - 8} y={y - 8} width={16} height={16} style={{ fill: "var(--ink)" }} />; })()}
          </svg>
          <table className="t"><tbody>{res.runs.map((r: any, i: number) => <tr key={i}><td><i className="dot" style={{ color: runColors[i % runColors.length] }} /> Run {i + 1}</td><td className="small">{r.stops.map((s: any) => s.name.replace(" station", "")).join(" → ")}</td>
            <td className="n">{num(r.litres)} L</td><td className="n">{num(r.km, 1)} km</td></tr>)}</tbody></table></>}
      </Panel>
    </div>
  );
}

// ================================================================== Revenue-Shield
export function RevenuePage() {
  return <ModuleGate id="revenue"><Revenue /></ModuleGate>;
}

function Revenue() {
  const [tab, setTab] = useState<"inspections" | "meters" | "balance" | "collections" | "inspectors">("inspections");
  const ov = useApi<any>("/api/c/revenue");
  return (
    <div className="stack">
      <PageHead title="Revenue-Shield" sub="Meters that are probably bypassed or tampered with, the transformers losing the most energy, and inspectors sent where recovery is likeliest." />
      {ov.data && <Figures items={[{ v: num(ov.data.flagged), l: `Meters above the theft threshold, of ${num(ov.data.meters)}`, flag: ov.data.flagged > 0 },
        { v: num(ov.data.inspections_open), l: "Inspections queued or assigned" }, { v: pct(ov.data.hit_rate, 0), l: "Inspections that found a problem" },
        { v: ngn(ov.data.recovered_minor), l: "Recovered" }, { v: pct(ov.data.atcc_loss, 1), l: "ATC&C loss, latest month" }]} />}
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "inspections", label: "Inspection queue" }, { id: "meters", label: "Meters" }, { id: "balance", label: "Energy balance" },
        { id: "collections", label: "Collections" }, { id: "inspectors", label: "Inspectors" }]} />
      {tab === "inspections" && <Inspections onChange={() => ov.reload()} />}
      {tab === "meters" && <Meters />}
      {tab === "balance" && <Balance />}
      {tab === "collections" && <Collections />}
      {tab === "inspectors" && <Inspectors />}
    </div>
  );
}

function Inspections({ onChange }: { onChange: () => void }) {
  const { me } = useSession();
  const [status, setStatus] = useState("");
  const { data, reload } = useApi<any[]>(`/api/c/revenue/inspections?status=${status}`, [status]);
  const insp = useApi<any[]>("/api/c/revenue/inspectors");
  const [sel, setSel] = useState<any>(null);
  const [agent, setAgent] = useState("");
  const { busy, run } = useAction();
  const analyst = can(me!.role, "analyst");
  const rows = (data || []).filter((i) => status || i.status !== "cancelled");
  return (
    <>
      <div className="row">
        <select style={{ width: 200 }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">All</option><option value="queued">Queued</option><option value="assigned">Assigned</option><option value="done">Done</option></select>
        <span className="grow" />
        {analyst && <><button className="btn ghost" disabled={busy} onClick={async () => { await run(() => api.post("/api/c/revenue/score"), "Every meter re-scored"); reload(); onChange(); }}>Re-score meters</button>
          <button className="btn ghost" disabled={busy} onClick={async () => { const r: any = await run(() => api.post("/api/c/revenue/inspections/build")); if (r) { reload(); onChange(); } }}>Add new suspects to the queue</button>
          <button className="btn primary" disabled={busy} onClick={async () => { const r: any = await run(() => api.post("/api/c/revenue/inspections/auto-assign")); if (r) { reload(); onChange(); } }}>Assign by zone</button></>}
      </div>
      <Panel flush>
        {!data ? <Loading /> : !rows.length ? <Empty title="Nothing in the queue">Meters above the theft threshold are queued each night, ranked by expected recovery.</Empty> :
          <div className="scroll"><table className="t"><thead><tr><th>Job</th><th>Customer</th><th className="n">Theft score</th><th>Why</th><th className="n">Expected recovery</th><th>Inspector</th><th>Status</th></tr></thead>
            <tbody>{rows.map((i) => <tr key={i.id} className={analyst && i.status !== "done" ? "click" : ""} onClick={() => { if (analyst && i.status !== "done") { setSel(i); setAgent(i.agent_id || ""); } }}>
              <td><b>{i.code}</b><div className="small muted">{i.meter_no}</div></td><td>{i.customer}<div className="small muted">{i.zone}</div></td>
              <td className={`n ${(i.theft_score || 0) >= 60 ? "prob hi" : ""}`}>{num(i.theft_score)}</td><td className="small" style={{ maxWidth: 380 }}>{i.reason}</td>
              <td className="n">{i.status === "done" ? ngn(i.recovered_minor) : ngn(i.expected_recovery_minor)}{i.status === "done" && <div className="small muted">recovered</div>}</td>
              <td>{i.agent || <span className="muted">–</span>}</td><td>{i.status === "done" ? <Status s={i.result === "theft_confirmed" ? "confirmed" : i.result === "no_issue" ? "closed" : i.result === "no_access" ? "stalled" : "review"} /> : <Status s={i.status} />}
                {i.status === "done" && <div className="small muted">{wordify(i.result)}</div>}</td></tr>)}</tbody></table></div>}
      </Panel>
      {sel && <Modal title={`Assign ${sel.code}`} onClose={() => setSel(null)} footer={<button className="btn primary" disabled={busy || !agent} onClick={async () => { if (await run(() => api.post(`/api/c/revenue/inspections/${sel.id}/assign`, { agent_id: agent }), "Assigned; it reaches the inspector's phone on their next sync")) { setSel(null); reload(); } }}>Assign</button>}>
        <p>{sel.customer}, meter {sel.meter_no} ({sel.zone}).</p>
        <p className="small muted">{sel.reason}</p>
        <Field label="Inspector"><select value={agent} onChange={(e) => setAgent(e.target.value)}><option value="">Choose</option>{(insp.data || []).filter((a) => a.active).map((a) => <option key={a.id} value={a.id}>{a.name} · {a.zone} ({a.assigned} open)</option>)}</select></Field>
      </Modal>}
    </>
  );
}

function Meters() {
  const [q, setQ] = useState("");
  const [min, setMin] = useState(0);
  const { data } = useApi<any[]>(`/api/c/revenue/meters?q=${encodeURIComponent(q)}&min_score=${min}`, [q, min]);
  const [sel, setSel] = useState<string | null>(null);
  return (
    <>
      <div className="row"><input style={{ maxWidth: 300 }} placeholder="Meter number or customer" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search meters" />
        <select style={{ width: 200 }} value={min} onChange={(e) => setMin(+e.target.value)} aria-label="Minimum score"><option value={0}>Any score</option><option value={40}>40 and above</option><option value={60}>60 and above</option></select></div>
      <Panel flush>
        {!data ? <Loading /> : !data.length ? <Empty title="No meters match" /> :
          <div className="scroll"><table className="t"><thead><tr><th>Meter</th><th>Customer</th><th>Tariff</th><th>Transformer</th><th className="n">Theft score</th><th>Signals</th><th className="n">Payment risk</th></tr></thead>
            <tbody>{data.map((m) => <tr key={m.id} className="click" onClick={() => setSel(m.id)}><td><b>{m.meter_no}</b><div className="small muted">{m.payment}</div></td><td>{m.customer}<div className="small muted">{m.zone}</div></td>
              <td>Band {m.tariff}</td><td>{m.transformer}</td><td className={`n ${(m.theft_score || 0) >= 60 ? "prob hi" : ""}`}>{num(m.theft_score)}</td>
              <td><div className="flagchips">{(m.factors || []).slice(0, 4).map((f: any) => <Tag key={f.code} tone={f.code === "confirmed" ? "red" : undefined}>{wordify(f.code)}</Tag>)}</div></td>
              <td className="n">{num(m.risk_score)}</td></tr>)}</tbody></table></div>}
      </Panel>
      {sel && <MeterModal id={sel} onClose={() => setSel(null)} />}
    </>
  );
}

function MeterModal({ id, onClose }: { id: string; onClose: () => void }) {
  const { data } = useApi<any>(`/api/c/revenue/meters/${id}`);
  return (
    <Modal wide title={data ? `${data.meter_no} · ${data.customer}` : "Meter"} onClose={onClose}>
      {!data ? <Loading /> : <div className="stack">
        <Figures items={[{ v: num(data.theft_score), l: "Theft score", flag: (data.theft_score || 0) >= 60 }, { v: num(data.risk_score), l: "Payment risk" }, { v: `Band ${data.tariff}`, l: data.tariff_changed_on ? `Tariff changed ${data.tariff_changed_on}` : "Tariff" }]} />
        <Panel title="Daily consumption (kWh)"><LineChart height={200} yFmt={(v) => num(v, 1)} series={[{ name: "kWh", color: "var(--primary)", points: data.days.map((d: any) => ({ x: d.day.slice(5), y: d.kwh })) }]} /></Panel>
        {(data.factors || []).length > 0 && <ul className="checks">{data.factors.map((f: any) => <li key={f.code}><span className="mark n">!</span><span><b>{wordify(f.code)}</b> <span className="muted small">+{f.weight}</span><br /><span className="small">{f.detail}</span></span></li>)}</ul>}
        <div className="cols">
          <div><h3 style={{ marginBottom: 8 }}>Bills</h3><table className="t"><tbody>{data.bills.map((b: any) => <tr key={b.id}><td>{b.period}</td><td className="n">{num(b.kwh)} kWh</td><td className="n">{ngn(b.amount_minor)}</td>
            <td className="n">{b.paid_minor >= b.amount_minor * 0.98 ? <Tag tone="green">paid</Tag> : <Tag tone="red">{ngn(b.amount_minor - b.paid_minor)} owed</Tag>}</td></tr>)}</tbody></table></div>
          <div><h3 style={{ marginBottom: 8 }}>Tamper events and visits</h3>
            {!data.tamper.length && !data.inspections.length ? <p className="muted">None recorded.</p> : <table className="t"><tbody>
              {data.tamper.map((t: any) => <tr key={t.id}><td>{date(t.ts)}</td><td>{wordify(t.kind)}</td></tr>)}
              {data.inspections.map((i: any) => <tr key={i.id}><td>{date(i.done_at || i.created_at)}</td><td>Inspection {i.code}: {i.result ? wordify(i.result) : i.status}</td></tr>)}</tbody></table>}</div>
        </div>
      </div>}
    </Modal>
  );
}

function Balance() {
  const { me } = useSession();
  const { data } = useApi<any[]>("/api/c/revenue/balance");
  return (
    <div className="stack">
      <Panel flush title="Energy delivered by each transformer against what its meters recorded, last 30 days">
        {!data ? <Loading /> : !data.length ? <Empty title="No transformer energy loaded" /> :
          <table className="t"><thead><tr><th>Transformer</th><th>Feeder</th><th className="n">Meters</th><th className="n">Out (kWh)</th><th className="n">Metered (kWh)</th><th className="n">Loss</th><th className="n">Beyond 8% technical</th><th className="n">Flagged meters</th></tr></thead>
            <tbody>{data.map((t) => <tr key={t.transformer_id}><td><b>{t.code}</b><div className="small muted">{t.zone}</div></td><td className="small">{t.feeder}</td><td className="n">{t.meters}</td>
              <td className="n">{num(t.kwh_out)}</td><td className="n">{num(t.kwh_metered)}</td><td className={`n ${t.loss_pct > 15 ? "prob hi" : ""}`}>{num(t.loss_pct, 1)}%</td>
              <td className="n">{num(t.excess_kwh)} kWh<div className="small muted">{ngn(t.excess_value_minor)}</div></td><td className="n">{t.flagged_meters}</td></tr>)}</tbody></table>}
      </Panel>
      {can(me!.role, "analyst") && <Panel title="Load data"><div className="stack">
        <Upload path="/api/c/revenue/meters/upload" label="Customer meters" />
        <Upload path="/api/c/revenue/intervals/upload" label="Interval reads" />
        <Upload path="/api/c/revenue/tamper/upload" label="Tamper events" />
        <Upload path="/api/c/revenue/transformer-energy/upload" label="Transformer energy" />
        <Upload path="/api/c/revenue/bills/upload" label="Bills and payments" />
      </div></Panel>}
    </div>
  );
}

function Collections() {
  const { data } = useApi<any>("/api/c/revenue/collections");
  if (!data) return <Loading />;
  if (!data.months.length) return <Empty title="No billing data yet" />;
  const ms = data.months.filter((m: any) => m.collection_eff !== null);
  return (
    <div className="stack">
      <div className="cols wide-left">
        <Panel title="Efficiency by month">
          <LineChart height={220} yFmt={(v) => `${(v * 100).toFixed(0)}%`} series={[
            { name: "Collection efficiency", color: "var(--primary)", points: ms.map((m: any) => ({ x: m.period, y: m.collection_eff })) },
            { name: "ATC&C loss", color: "var(--alert)", points: ms.map((m: any) => ({ x: m.period, y: m.atcc_loss ?? 0 })) }]} />
          <p className="small muted" style={{ marginTop: 8 }}>ATC&C loss = 1 − billing efficiency × collection efficiency. Billing efficiency compares billed energy with energy delivered to the network.</p>
        </Panel>
        <Panel title="Billed and collected, latest month">
          {(() => { const m = data.months[data.months.length - 1]; return <BarList fmt={(v) => ngn(v)} items={[{ label: "Billed", value: m.billed_minor }, { label: "Collected", value: m.collected_minor }]} />; })()}
        </Panel>
      </div>
      <Panel flush title="Customers most likely not to pay">
        <table className="t"><thead><tr><th>Customer</th><th>Meter</th><th className="n">Payment risk</th><th className="n">Owed</th></tr></thead>
          <tbody>{data.at_risk.map((m: any) => <tr key={m.id}><td>{m.customer}<div className="small muted">{m.zone}</div></td><td>{m.meter_no}</td><td className="n prob hi">{num(m.risk_score)}</td><td className="n">{ngn(m.arrears_minor)}</td></tr>)}</tbody></table>
      </Panel>
    </div>
  );
}

function Inspectors() {
  const { me } = useSession();
  const { data, reload } = useApi<any[]>("/api/c/revenue/inspectors");
  const [add, setAdd] = useState(false);
  const [f, setF] = useState({ code: "", name: "", email: "", phone: "", zone: "" });
  const { busy, run } = useAction();
  return (
    <>
      {can(me!.role, "admin") && <div className="row end"><button className="btn primary" onClick={() => setAdd(true)}>Add inspector</button></div>}
      <Panel flush>
        {!data ? <Loading /> : !data.length ? <Empty title="No inspectors yet" /> :
          <table className="t"><thead><tr><th>Inspector</th><th>Zone</th><th className="n">Open jobs</th><th className="n">Done</th><th className="n">Hit rate</th><th className="n">Recovered</th><th>Last sync</th></tr></thead>
            <tbody>{data.map((a) => <tr key={a.id}><td><b>{a.name}</b><div className="small muted">{a.code} · {a.email || "no sign-in yet"}</div></td><td>{a.zone}</td><td className="n">{a.assigned}</td><td className="n">{a.done}</td>
              <td className="n">{pct(a.hit_rate, 0)}</td><td className="n">{ngn(a.recovered_minor)}</td><td className="small">{ago(a.last_sync)}</td></tr>)}</tbody></table>}
      </Panel>
      <p className="small muted">An inspector signs in with the email on their record (invite them under Team with the Field inspector role) and works from /field, offline if needed.</p>
      {add && <Modal title="Add inspector" onClose={() => setAdd(false)} footer={<button className="btn primary" disabled={busy} onClick={async () => { if (await run(() => api.post("/api/c/revenue/inspectors", f), "Inspector saved")) { setAdd(false); reload(); } }}>Save</button>}>
        <div className="grid2"><Field label="Code"><input value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} placeholder="IN-007" /></Field>
          <Field label="Zone"><input value={f.zone} onChange={(e) => setF({ ...f, zone: e.target.value })} /></Field></div>
        <Field label="Name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <div className="grid2"><Field label="Email (for sign-in)"><input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Phone"><input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field></div>
      </Modal>}
    </>
  );
}
