import React, { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { GROUPS, MODULE_NAV, ModuleGate, PageHead } from "../components/Shell";
import { BarList, Empty, ErrorNote, Field, Figures, LineChart, Loading, Modal, Panel, Status, Tabs, useAction, useApi, useToast } from "../components/ui";
import { ago, api, date, money, num, pct } from "../lib/api";
import { can, useSession } from "../lib/session";

export const usd = (v: number | null | undefined) => money(v, "USD");
export const ngn = (v: number | null | undefined) => money(v, "NGN", true);
export const fmt1 = (v: number | null | undefined, unit = "") => (v === null || v === undefined ? "–" : `${num(v, 1)}${unit}`);

// ------------------------------------------------------------------ shared bits
export function Upload({ path, label, extra, onDone, accept = ".csv,.xlsx,.json" }: {
  path: string; label: string; extra?: Record<string, string>; onDone?: (r: any) => void; accept?: string;
}) {
  const [file, setFile] = useState<File | null>(null);
  const { busy, run } = useAction();
  const toast = useToast();
  return (
    <form className="upload" onSubmit={async (e) => {
      e.preventDefault();
      if (!file) return;
      const fd = new FormData();
      fd.append("file", file);
      Object.entries(extra || {}).forEach(([k, v]) => fd.append(k, v));
      const r: any = await run(() => api.form(path, fd));
      if (r) {
        const errs = Array.isArray(r.errors) ? r.errors.length : r.errors || r.rejected || 0;
        toast(`${r.loaded ?? r.accepted ?? "Loaded"} rows loaded${errs ? `, ${errs} skipped` : ""}`);
        onDone?.(r);
      }
    }}>
      <span className="small" style={{ fontWeight: 600, width: 210 }}>{label}</span>
      <input type="file" accept={accept} aria-label={label} onChange={(e) => setFile(e.target.files?.[0] || null)} />
      <button className="btn sm ghost" disabled={!file || busy}>{busy ? "Uploading…" : "Upload"}</button>
    </form>
  );
}

export function Health({ v }: { v: number | null }) {
  if (v === null || v === undefined) return <span className="muted">–</span>;
  return (
    <span className={`health ${v < 40 ? "lo" : v < 70 ? "mid" : ""}`}>
      <span className="bar"><i style={{ width: `${v}%` }} /></span><span className="num small">{v.toFixed(0)}</span>
    </span>
  );
}

const wordify = (s: string) => s.replace(/_/g, " ");
const prob = (v: number | null | undefined) => (v !== null && v !== undefined && v >= 0.995 ? "over 99%" : pct(v, 0));

// ------------------------------------------------------------------ overview
export function Overview() {
  const { me, catalog } = useSession();
  const { data, error } = useApi<any>("/api/c/overview");
  const org = me!.org!;
  if (error) return <ErrorNote error={error} />;
  if (!data) return <Loading />;
  const mod = (id: string) => catalog?.modules.find((m) => m.id === id);
  const blocks: Record<string, { items: { v: React.ReactNode; l: string; flag?: boolean }[]; link: string }> = {
    optimus: data.optimus && { link: "/app/optimus", items: [
      { v: num(data.optimus.assets), l: "Machines monitored" }, { v: num(data.optimus.at_risk), l: "Likely to fail within 7 days", flag: data.optimus.at_risk > 0 },
      { v: fmt1(data.optimus.avg_health), l: "Average health (of 100)" }, { v: num(data.optimus.open_work_orders), l: "Open work orders" }] },
    reservoir: data.reservoir && { link: "/app/reservoir", items: [
      { v: num(data.reservoir.wells), l: "Wells" }, { v: num(data.reservoir.wells_with_logs), l: "Wells with interpreted logs" }, { v: num(data.reservoir.datasets), l: "Datasets catalogued" }] },
    flare: data.flare && { link: "/app/flare", items: [
      { v: `${num(data.flare.flared_mscf)} mscf`, l: `Flared in ${data.flare.period}` }, { v: usd(data.flare.penalty_usd), l: "Estimated penalty" },
      { v: num(data.flare.facilities_over_cap), l: "Facilities over the intensity cap", flag: data.flare.facilities_over_cap > 0 },
      { v: num(data.flare.under_reported_days_30d), l: "Days metered well below satellite (30 d)", flag: data.flare.under_reported_days_30d > 0 }] },
    sentinel: data.sentinel && { link: "/app/sentinel", items: [
      { v: `${num(data.sentinel.km_monitored)} km`, l: "Pipeline monitored" }, { v: num(data.sentinel.open), l: "Open incidents", flag: data.sentinel.open > 0 },
      { v: data.sentinel.median_detection_min !== null ? `${fmt1(data.sentinel.median_detection_min)} min` : "–", l: "Median leak detection time" },
      { v: num(data.sentinel.corrosion_forecasts), l: "Corrosion forecasts under 5 years" }] },
    fuelchain: data.fuelchain && { link: "/app/fuel", items: [
      { v: num(data.fuelchain.trips_30d), l: "Tanker trips (30 days)" }, { v: num(data.fuelchain.in_transit), l: "In transit now" },
      { v: num(data.fuelchain.disputed), l: "Disputed deliveries", flag: data.fuelchain.disputed > 0 }, { v: data.fuelchain.loss_pct !== null ? `${num(data.fuelchain.loss_pct, 2)}%` : "–", l: "Product lost in transit" }] },
    revenue: data.revenue && { link: "/app/revenue", items: [
      { v: num(data.revenue.meters), l: "Meters scored" }, { v: num(data.revenue.flagged), l: "Likely tampered or bypassed", flag: data.revenue.flagged > 0 },
      { v: pct(data.revenue.hit_rate, 0), l: "Inspection hit rate" }, { v: pct(data.revenue.atcc_loss, 1), l: "ATC&C loss, latest month" }] },
  };
  const has = (id: string) => org.modules.includes(id);
  return (
    <div className="stack">
      <PageHead title={org.name} sub={`${data.facilities} facilities, ${data.devices} connected devices.`}
        actions={data.facilities === 0 && can(me!.role, "admin") ? <Link className="btn primary" to="/app/get-started">Load sample data</Link> : undefined} />
      {GROUPS.map((g) => {
        const ids = MODULE_NAV.filter((m) => m.group === g && has(m.id)).map((m) => m.id);
        if (!ids.length) return null;
        return (
          <section key={g}>
            <h3 className="group-label">{g}</h3>
            <div className="stack">
              {ids.map((id) => blocks[id] && (
                <div key={id}>
                  <div className="row between" style={{ marginBottom: 6 }}>
                    <b>{(mod(id) as any)?.code}<span className="muted" style={{ fontWeight: 400 }}> · {mod(id)?.short}</span></b>
                    <Link to={blocks[id].link} className="small">Open</Link>
                  </div>
                  <Figures items={blocks[id].items} />
                </div>
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}

// ------------------------------------------------------------------ facilities, devices and data templates
export function MasterData() {
  const { me } = useSession();
  const [tab, setTab] = useState<"facilities" | "devices" | "templates">("facilities");
  const fac = useApi<any[]>("/api/c/facilities");
  const dev = useApi<any[]>("/api/c/devices");
  const tpl = useApi<Record<string, { title: string; columns: string }>>("/api/c/templates");
  const [add, setAdd] = useState(false);
  const [issue, setIssue] = useState(false);
  const [issued, setIssued] = useState<any>(null);
  const [f, setF] = useState<any>({ code: "", name: "", kind: "field", lat: "", lon: "", radius_m: 500, oil_bpd_class: "" });
  const [d, setD] = useState<any>({ code: "", kind: "scada", facility_id: "" });
  const { busy, run } = useAction();
  const admin = can(me!.role, "admin");
  return (
    <div className="stack">
      <PageHead title="Facilities & data" sub="The places your plan counts, the devices that send data, and the file layouts every upload accepts."
        actions={admin && tab === "facilities" ? <button className="btn primary" onClick={() => setAdd(true)}>Add facility</button>
          : admin && tab === "devices" ? <button className="btn primary" onClick={() => setIssue(true)}>Connect a device</button> : undefined} />
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "facilities", label: "Facilities" }, { id: "devices", label: "Devices" }, { id: "templates", label: "File templates" }]} />
      {tab === "facilities" && <>
        <Panel flush>
          {!fac.data ? <Loading /> : !fac.data.length ? <Empty title="No facilities yet">Add a field, terminal, depot, plant or distribution network, or load sample data from Get started.</Empty> :
            <table className="t"><thead><tr><th>Code</th><th>Name</th><th>Kind</th><th className="n">Location</th><th className="n">Geofence</th><th className="n">Oil class (bbl/d)</th></tr></thead>
              <tbody>{fac.data.map((x) => <tr key={x.id}><td><b>{x.code}</b></td><td>{x.name}</td><td>{wordify(x.kind)}</td>
                <td className="n small">{x.lat !== null ? `${x.lat.toFixed(3)}, ${x.lon.toFixed(3)}` : "–"}</td><td className="n">{num(x.radius_m)} m</td><td className="n">{num(x.oil_bpd_class)}</td></tr>)}</tbody></table>}
        </Panel>
        {admin && <Panel title="Upload facilities"><Upload path="/api/c/facilities/upload" label="Facilities file" onDone={() => fac.reload()} /></Panel>}
      </>}
      {tab === "devices" && <Panel flush>
        {!dev.data ? <Loading /> : !dev.data.length ? <Empty title="No devices connected">A device is anything that posts data: a SCADA or historian gateway, a DAS interrogator, a tanker tracker or a meter head-end system.</Empty> :
          <table className="t"><thead><tr><th>Code</th><th>Sends</th><th className="n">Messages</th><th>Last seen</th><th /></tr></thead>
            <tbody>{dev.data.map((x) => <tr key={x.id}><td><b>{x.code}</b></td><td>{wordify(x.kind)}</td><td className="n">{num(x.messages)}</td><td>{ago(x.last_seen_at)}</td>
              <td className="n">{admin && <button className="linkbtn small" onClick={async () => { if (confirm(`Revoke ${x.code}? It will stop being able to send data.`)) { await run(() => api.del(`/api/c/devices/${encodeURIComponent(x.code)}`), "Device revoked"); dev.reload(); } }}>Revoke</button>}</td></tr>)}</tbody></table>}
      </Panel>}
      {tab === "templates" && <Panel flush>
        {!tpl.data ? <Loading /> : <table className="t"><thead><tr><th>Data</th><th>Columns</th><th /></tr></thead>
          <tbody>{Object.entries(tpl.data).map(([k, t]) => <tr key={k}><td><b>{t.title}</b></td><td><code>{t.columns}</code></td>
            <td className="n"><button className="linkbtn small" onClick={() => api.download(`/api/c/templates/${k}.csv`, undefined, `${k}.csv`)}>Download</button></td></tr>)}</tbody></table>}
      </Panel>}
      {add && <Modal title="Add a facility" onClose={() => setAdd(false)} footer={<button className="btn primary" disabled={busy} onClick={async () => {
        const body = { ...f, code: f.code.trim(), lat: f.lat === "" ? null : +f.lat, lon: f.lon === "" ? null : +f.lon, radius_m: +f.radius_m, oil_bpd_class: f.oil_bpd_class === "" ? null : +f.oil_bpd_class };
        if (await run(() => api.post("/api/c/facilities", body), "Facility saved")) { setAdd(false); fac.reload(); }
      }}>Save facility</button>}>
        <div className="grid2">
          <Field label="Code"><input value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} placeholder="OBD" /></Field>
          <Field label="Kind"><select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{["field", "flow_station", "terminal", "depot", "plant", "network"].map((k) => <option key={k} value={k}>{wordify(k)}</option>)}</select></Field>
        </div>
        <Field label="Name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <div className="grid3">
          <Field label="Latitude"><input value={f.lat} onChange={(e) => setF({ ...f, lat: e.target.value })} /></Field>
          <Field label="Longitude"><input value={f.lon} onChange={(e) => setF({ ...f, lon: e.target.value })} /></Field>
          <Field label="Geofence (m)"><input type="number" value={f.radius_m} onChange={(e) => setF({ ...f, radius_m: e.target.value })} /></Field>
        </div>
        <Field label="Oil production class (bbl/d)" hint="Used to pick the flare penalty rate. Leave empty for non-producing sites."><input value={f.oil_bpd_class} onChange={(e) => setF({ ...f, oil_bpd_class: e.target.value })} /></Field>
      </Modal>}
      {issue && <Modal title="Connect a device" onClose={() => { setIssue(false); setIssued(null); }} footer={!issued ? <button className="btn primary" disabled={busy || d.code.length < 2} onClick={async () => {
        const r = await run(() => api.post("/api/c/devices", { ...d, facility_id: d.facility_id || null }));
        if (r) { setIssued(r); dev.reload(); }
      }}>Issue key</button> : <button className="btn" onClick={() => { setIssue(false); setIssued(null); }}>Done</button>}>
        {!issued ? <>
          <Field label="Device code"><input value={d.code} onChange={(e) => setD({ ...d, code: e.target.value })} placeholder="SCADA-OBD-1" /></Field>
          <div className="grid2">
            <Field label="It sends"><select value={d.kind} onChange={(e) => setD({ ...d, kind: e.target.value })}>
              <option value="scada">Sensor readings (SCADA / historian)</option><option value="flow">Pipeline pressure and flow</option><option value="das">DAS acoustic events</option>
              <option value="tracker">Tanker GPS</option><option value="meter_headend">Meter reads and tamper events</option></select></Field>
            <Field label="Facility (optional)"><select value={d.facility_id} onChange={(e) => setD({ ...d, facility_id: e.target.value })}><option value="">None</option>
              {(fac.data || []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
          </div>
        </> : <div className="stack">
          <div className="note warn">Copy this key now. It is shown once; only a fingerprint of it is stored.</div>
          <pre className="code">{issued.key}</pre>
          <p className="small muted">{issued.note}</p>
        </div>}
      </Modal>}
    </div>
  );
}

// ================================================================== Optimus-PROD
export function OptimusPage() {
  return <ModuleGate id="optimus"><Optimus /></ModuleGate>;
}

function Optimus() {
  const { me } = useSession();
  const [tab, setTab] = useState<"equipment" | "orders" | "production">("equipment");
  const ov = useApi<any>("/api/c/optimus");
  const assets = useApi<any[]>("/api/c/optimus/assets");
  const [sel, setSel] = useState<string | null>(null);
  const { busy, run } = useAction();
  const analyst = can(me!.role, "analyst");
  const m = ov.data?.model || {};
  return (
    <div className="stack">
      <PageHead title="Optimus-PROD" sub="Equipment health from sensor trends, the chance each machine fails in the next 7 days, and where production is being lost."
        actions={analyst && <>
          <button className="btn ghost" disabled={busy} onClick={async () => { await run(() => api.post("/api/c/optimus/train"), "Model retrained on your failure history"); ov.reload(); }}>Retrain model</button>
          <button className="btn primary" disabled={busy} onClick={async () => { await run(() => api.post("/api/c/optimus/score"), "Every machine re-scored"); ov.reload(); assets.reload(); }}>Score now</button></>} />
      {ov.data && <Figures items={[{ v: num(ov.data.assets), l: "Machines" }, { v: num(ov.data.at_risk), l: "Over the alert threshold", flag: ov.data.at_risk > 0 },
        { v: fmt1(ov.data.avg_health), l: "Average health" }, { v: num(ov.data.open_work_orders), l: "Open work orders" },
        { v: m.windows ? `${m.used ? "Model + rule" : "Rule"}` : "Rule", l: m.windows ? `AUC ${m.auc ?? "–"} vs rule ${m.rule_auc ?? "–"} on ${num(m.failures)} failures` : "Not enough failures to train yet" }]} />}
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "equipment", label: "Equipment" }, { id: "orders", label: "Work orders" }, { id: "production", label: "Production" }]} />
      {tab === "equipment" && <>
        <Panel flush>
          {!assets.data ? <Loading /> : !assets.data.length ? <Empty title="No equipment yet">Upload your equipment register and a historian export below, or load sample data.</Empty> :
            <div className="scroll"><table className="t"><thead><tr><th>Tag</th><th>Machine</th><th>Health</th><th className="n">Fails within 7 days</th><th className="n">Remaining life</th><th>Why</th></tr></thead>
              <tbody>{assets.data.map((a) => (
                <tr key={a.id} className="click" onClick={() => setSel(a.id)}>
                  <td><b>{a.tag}</b></td><td>{a.name}<div className="small muted">{a.facility} · criticality {a.criticality}</div></td>
                  <td><Health v={a.health} /></td>
                  <td className={`n prob ${(a.failure_prob || 0) >= 0.5 ? "hi" : ""}`}>{prob(a.failure_prob)}</td>
                  <td className="n">{a.rul_days !== null ? `${num(a.rul_days)} days` : "–"}</td>
                  <td className="small">{a.drivers?.[0] || <span className="muted">Within normal range</span>}</td>
                </tr>))}</tbody></table></div>}
        </Panel>
        {analyst && <Panel title="Load data">
          <div className="stack">
            <Upload path="/api/c/optimus/assets/upload" label="Equipment register" onDone={() => assets.reload()} />
            <Upload path="/api/c/optimus/readings/upload" label="Sensor readings" />
            <Upload path="/api/c/optimus/events/upload" label="Failure history" />
            <p className="small muted">Machines can also stream readings from a SCADA gateway: connect one under Facilities & data &gt; Devices.</p>
          </div>
        </Panel>}
      </>}
      {tab === "orders" && <WorkOrders />}
      {tab === "production" && <Production />}
      {sel && <AssetModal id={sel} onClose={() => setSel(null)} />}
    </div>
  );
}

const SENSOR_LABEL: Record<string, string> = { vibration_mm_s: "Vibration (mm/s)", temperature_c: "Temperature (°C)", pressure_bar: "Pressure (bar)", current_a: "Motor current (A)", flow_m3h: "Flow (m³/h)" };

function AssetModal({ id, onClose }: { id: string; onClose: () => void }) {
  const { data } = useApi<any>(`/api/c/optimus/assets/${id}`);
  return (
    <Modal wide title={data ? `${data.tag} · ${data.name}` : "Machine"} onClose={onClose}>
      {!data ? <Loading /> : <div className="stack">
        <Figures items={[{ v: fmt1(data.health), l: "Health" }, { v: prob(data.failure_prob), l: "Fails within 7 days", flag: (data.failure_prob || 0) >= 0.5 },
          { v: data.rul_days !== null ? `${num(data.rul_days)} d` : "–", l: "Until the trip limit at this trend" }]} />
        {data.drivers?.length > 0 && <ul style={{ margin: 0 }}>{data.drivers.map((d: string) => <li key={d}>{d}</li>)}</ul>}
        {Object.entries(data.series as Record<string, { t: string; v: number }[]>).map(([sensor, pts]) => {
          const lim = data.limits?.[sensor];
          const series = [{ name: SENSOR_LABEL[sensor] || sensor, color: "var(--primary)", points: pts.map((p) => ({ x: p.t.slice(5, 10), y: p.v })) }];
          if (lim?.alarm) series.push({ name: "Alarm", color: "var(--ink-2)", points: pts.map((p) => ({ x: p.t.slice(5, 10), y: lim.alarm })) });
          if (lim?.trip) series.push({ name: "Trip", color: "var(--alert)", points: pts.map((p) => ({ x: p.t.slice(5, 10), y: lim.trip })) });
          return <div key={sensor}><b className="small">{SENSOR_LABEL[sensor] || sensor}, last 21 days</b><LineChart height={170} series={series} yFmt={(v) => v.toFixed(1)} /></div>;
        })}
        <div className="cols">
          <div><h3 style={{ marginBottom: 8 }}>History</h3>
            {data.events.length ? <table className="t"><tbody>{data.events.map((e: any) => <tr key={e.id}><td>{date(e.at)}</td><td><Status s={e.kind === "failure" ? "failed" : e.kind} /></td><td className="small">{e.mode}</td></tr>)}</tbody></table> : <p className="muted">No events recorded.</p>}</div>
          <div><h3 style={{ marginBottom: 8 }}>Parts to have ready</h3>
            {data.parts.length ? <ul>{data.parts.map((p: any) => <li key={p.part}>{p.part}{p.lead_days ? <span className="muted small">, {p.lead_days} days lead time</span> : null}</li>)}</ul> : <p className="muted">No parts list on file.</p>}</div>
        </div>
      </div>}
    </Modal>
  );
}

function WorkOrders() {
  const { me } = useSession();
  const [status, setStatus] = useState("open");
  const { data, reload } = useApi<any[]>(`/api/c/optimus/work-orders?status=${status}`, [status]);
  const [close, setClose] = useState<any>(null);
  const [f, setF] = useState({ status: "done", note: "", failure_found: "" });
  const { busy, run } = useAction();
  return (
    <>
      <div className="row"><select style={{ width: 200 }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
        <option value="open">Open and scheduled</option><option value="done">Done</option><option value="cancelled">Cancelled</option><option value="">All</option></select></div>
      <Panel flush>
        {!data ? <Loading /> : !data.length ? <Empty title="No work orders here">Predictive work orders are raised when a machine crosses the alert threshold.</Empty> :
          <table className="t"><thead><tr><th>Order</th><th>Machine</th><th>Why</th><th>Priority</th><th>Due</th><th>Parts</th><th>Status</th><th /></tr></thead>
            <tbody>{data.map((w) => <tr key={w.id}><td><b>{w.code}</b><div className="small muted">{w.source}</div></td><td>{w.asset_tag}<div className="small muted">{w.asset}</div></td>
              <td className="small" style={{ maxWidth: 360 }}>{w.title.split(": ").slice(1).join(": ") || w.title}<div className="muted">{prob(w.evidence?.failure_prob)} within 7 days</div></td>
              <td><Status s={w.priority} /></td><td>{date(w.due_at)}<div className="small muted">{ago(w.due_at)}</div></td>
              <td className="small">{(w.parts || []).map((p: any) => p.part).join(", ") || "–"}</td><td><Status s={w.status} /></td>
              <td className="n">{can(me!.role, "analyst") && ["open", "scheduled"].includes(w.status) && <button className="btn sm ghost" onClick={() => { setClose(w); setF({ status: "done", note: "", failure_found: "" }); }}>Update</button>}</td></tr>)}</tbody></table>}
      </Panel>
      {close && <Modal title={`Update ${close.code}`} onClose={() => setClose(null)} footer={<button className="btn primary" disabled={busy} onClick={async () => {
        if (await run(() => api.post(`/api/c/optimus/work-orders/${close.id}`, f), "Work order updated")) { setClose(null); reload(); }
      }}>Save</button>}>
        <Field label="Status"><select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="scheduled">Scheduled</option><option value="done">Done</option><option value="cancelled">Cancelled</option></select></Field>
        {f.status === "done" && <Field label="What did the technician find?" hint="A failure mode found during the job teaches the model; leave empty if the machine was healthy.">
          <input value={f.failure_found} onChange={(e) => setF({ ...f, failure_found: e.target.value })} placeholder="bearing wear" /></Field>}
        <Field label="Note"><textarea value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
      </Modal>}
    </>
  );
}

function Production() {
  const [price, setPrice] = useState(75);
  const { data } = useApi<any>(`/api/c/optimus/production?oil_price_usd=${price}`, [price]);
  if (!data) return <Loading />;
  if (!data.trend.length) return <Empty title="No production data">Upload daily well production from Facilities & data, or load sample data.</Empty>;
  return (
    <div className="stack">
      <Figures items={[{ v: `${num(data.avg_bpd)} bbl/d`, l: "Average oil, last 30 days" }, { v: pct(data.efficiency, 1), l: "Of well-test potential" },
        { v: `${num(data.deferment_by_cause.reduce((a: number, b: any) => a + b.bbl, 0))} bbl`, l: "Deferred over 30 days", flag: true }]} />
      <div className="cols wide-left">
        <Panel title="Oil against potential">
          <LineChart series={[{ name: "Oil produced", color: "var(--primary)", points: data.trend.map((d: any) => ({ x: d.day.slice(5), y: d.oil })) },
            { name: "Potential (last well test)", color: "var(--faint)", points: data.trend.map((d: any) => ({ x: d.day.slice(5), y: d.potential })) }]} yFmt={(v) => num(v)} />
        </Panel>
        <Panel title="Deferment by cause (bbl)"><BarList items={data.deferment_by_cause.map((c: any) => ({ label: c.cause || "unrecorded", value: c.bbl }))} /></Panel>
      </div>
      <Panel title="Where the barrels are" actions={<label className="row small">Oil price (USD/bbl)<input style={{ width: 80 }} type="number" value={price} onChange={(e) => setPrice(+e.target.value || 0)} /></label>} flush>
        {!data.opportunities.length ? <Empty title="No wells stand out">Every well is near its potential with normal uptime and water cut.</Empty> :
          <table className="t"><thead><tr><th>Well</th><th className="n">Deferred (bbl/d)</th><th className="n">Value per month</th><th className="n">Uptime</th><th className="n">Water cut</th><th>What to check</th></tr></thead>
            <tbody>{data.opportunities.map((o: any) => <tr key={o.well_id}><td><b>{o.well}</b></td><td className="n">{num(o.deferred_bpd, 1)}</td><td className="n">{usd(o.value_usd_month)}</td>
              <td className="n">{pct(o.uptime, 0)}</td><td className="n">{pct(o.water_cut, 0)}</td><td className="small">{o.actions.join(". ")}</td></tr>)}</tbody></table>}
      </Panel>
    </div>
  );
}

// ================================================================== Reservoir AI
export function ReservoirPage() {
  return <ModuleGate id="reservoir"><Reservoir /></ModuleGate>;
}

function Reservoir() {
  const [tab, setTab] = useState<"forecasts" | "prospects" | "catalogue">("forecasts");
  const ov = useApi<any>("/api/c/reservoir");
  return (
    <div className="stack">
      <PageHead title="Reservoir AI" sub="Decline forecasts with their uncertainty, a prospectivity map between your wells, and one catalogue for every log and dataset." />
      {ov.data && <Figures items={[{ v: num(ov.data.wells), l: "Wells" }, { v: num(ov.data.wells_with_logs), l: "With interpreted logs" }, { v: num(ov.data.datasets), l: "Datasets" },
        { v: num(ov.data.fields.length), l: "Fields" }]} />}
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "forecasts", label: "Decline forecasts" }, { id: "prospects", label: "Prospectivity" }, { id: "catalogue", label: "Data catalogue" }]} />
      {tab === "forecasts" && <Forecasts />}
      {tab === "prospects" && ov.data && <Prospects fields={ov.data.fields} />}
      {tab === "catalogue" && <Catalogue fields={ov.data?.fields || []} onLoad={() => ov.reload()} />}
    </div>
  );
}

function Forecasts() {
  const { data } = useApi<any[]>("/api/c/reservoir/declines");
  const [sel, setSel] = useState<string | null>(null);
  const one = useApi<any>(sel ? `/api/c/reservoir/decline/${sel}?months=48` : null, [sel]);
  if (!data) return <Loading label="Fitting declines" />;
  if (!data.length) return <Empty title="No forecasts yet">Each well needs at least eight months of daily production.</Empty>;
  const d = one.data;
  const xs = d ? [...d.history.map((h: any) => h.month), ...d.forecast.map((f: any) => f.month)] : [];
  return (
    <div className="cols wide-right">
      <Panel flush>
        <div className="scroll"><table className="t"><thead><tr><th>Well</th><th className="n">Now (bbl/d)</th><th className="n">Remaining P50</th><th className="n">P90 to P10</th><th className="n">Backtest error</th></tr></thead>
          <tbody>{data.map((w) => <tr key={w.well_id} className="click" onClick={() => setSel(w.well_id)} style={sel === w.well_id ? { background: "var(--primary-wash)" } : undefined}>
            <td><b>{w.well}</b></td><td className="n">{num(w.current_bpd)}</td><td className="n">{num(w.eur_p50 / 1000)}k bbl</td>
            <td className="n small">{num(w.eur_p90 / 1000)}k to {num(w.eur_p10 / 1000)}k</td><td className="n">{w.backtest_mape !== null ? `${num(w.backtest_mape, 1)}%` : "–"}</td></tr>)}</tbody></table></div>
      </Panel>
      <Panel title={d ? `Arps decline: qi ${num(d.params.qi)} bbl/d, Di ${num(d.params.di_monthly * 100, 1)}%/month, b ${d.params.b}` : "Choose a well"}>
        {!sel ? <p className="muted">Pick a well to see its history, the P50 forecast and the P90 to P10 range.</p> : !d ? <Loading /> : <div className="stack">
          <LineChart height={260} yFmt={(v) => num(v)}
            band={xs.map((x: string, i: number) => { const f = d.forecast[i - d.history.length]; return { x, lo: f ? f.p90 : d.history[i].bpd, hi: f ? f.p10 : d.history[i].bpd }; })}
            series={[{ name: "History", color: "var(--ink)", points: xs.map((x: string, i: number) => ({ x, y: i < d.history.length ? d.history[i].bpd : d.forecast[0].p50 })) },
              { name: "P50 forecast", color: "var(--primary)", points: xs.map((x: string, i: number) => ({ x, y: i < d.history.length ? d.history[i].bpd : d.forecast[i - d.history.length].p50 })) }]} />
          <dl className="kv">
            <dt>Remaining to {d.economic_limit_bpd} bbl/d</dt><dd>P90 {num(d.eur_remaining.p90)} · P50 {num(d.eur_remaining.p50)} · P10 {num(d.eur_remaining.p10)} bbl</dd>
            <dt>Produced so far</dt><dd>{num(d.cum_bbl)} bbl since {d.history[0].month}</dd>
            {d.backtest && <><dt>Backtest</dt><dd>Fitted without the last {d.backtest.months} months, it forecast {num(d.backtest.forecast_bbl)} bbl against {num(d.backtest.actual_bbl)} actual ({num(d.backtest.mape_pct, 1)}% average monthly error)</dd></>}
            <dt>Uncertainty</dt><dd>{d.resamples} refits on resampled history. The band is wider when the history is noisier.</dd>
          </dl>
        </div>}
      </Panel>
    </div>
  );
}

function teal(t: number) {
  // sequential, light to dark petrol, one hue
  const a = [233, 243, 242], b = [10, 70, 73];
  const c = a.map((x, i) => Math.round(x + (b[i] - x) * Math.max(0, Math.min(1, t))));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

function Prospects({ fields }: { fields: any[] }) {
  const usable = fields.filter((f) => f.seismic_cells > 0);
  const [fid, setFid] = useState(usable[0]?.id || "");
  const { data, error, loading } = useApi<any>(fid ? `/api/c/reservoir/prospectivity/${fid}` : null, [fid]);
  const geo = useMemo(() => {
    if (!data) return null;
    const xs = data.grid.map((g: any) => g.x), ys = data.grid.map((g: any) => g.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    const step = Math.min(...xs.filter((x: number) => x > x0)) - x0 || 0.4;
    const W = 720, sc = W / (x1 - x0 + step), H = (y1 - y0 + step) * sc;
    const lo = Math.min(...data.grid.map((g: any) => g.mean)), hi = Math.max(...data.grid.map((g: any) => g.mean));
    return { x0, y1, step, sc, W, H, lo, hi };
  }, [data]);
  if (!usable.length) return <Empty title="No seismic attribute grid yet">Upload one under Data catalogue to map prospectivity between wells.</Empty>;
  return (
    <div className="stack">
      <div className="row"><select style={{ width: 260 }} value={fid} onChange={(e) => setFid(e.target.value)} aria-label="Field">{usable.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</select></div>
      <ErrorNote error={error} />
      {loading || !data || !geo ? <Loading label="Fitting the Gaussian process" /> : <>
        <Figures items={[{ v: `${num(data.validation.loo_mae_bpd)} bbl/d`, l: "Error predicting each well with it left out" },
          { v: `${num(data.validation.median_baseline_mae_bpd)} bbl/d`, l: "Error of guessing the field median" },
          { v: `${num(data.validation.skill_pct)}%`, l: "Better than the median guess" }, { v: num(data.validation.wells), l: "Wells used" }]} />
        <div className="cols wide-left">
          <Panel title="Expected first-90-day rate">
            <svg className="drawing" viewBox={`0 0 ${geo.W} ${geo.H + 20}`} role="img" aria-label="Prospectivity map">
              {data.grid.map((g: any, i: number) => <rect key={i} x={(g.x - geo.x0) * geo.sc} y={(geo.y1 - g.y) * geo.sc} width={geo.step * geo.sc + 0.5} height={geo.step * geo.sc + 0.5}
                fill={teal((g.mean - geo.lo) / (geo.hi - geo.lo || 1))} />)}
              {data.wells.map((w: any) => <g key={w.name}><circle className="well" cx={(w.x_km - geo.x0 + geo.step / 2) * geo.sc} cy={(geo.y1 - w.y_km + geo.step / 2) * geo.sc} r={4 + Math.sqrt(w.bpd) / 10} />
                <text x={(w.x_km - geo.x0 + geo.step / 2) * geo.sc + 8} y={(geo.y1 - w.y_km + geo.step / 2) * geo.sc + 4} className="lbl" style={{ fill: "#fff", paintOrder: "stroke", stroke: "rgba(10,70,73,.8)", strokeWidth: 3 }}>{w.name}</text></g>)}
              {data.sweet_spots.map((s: any, i: number) => <g key={i}><circle className="spot" cx={(s.x_km - geo.x0 + geo.step / 2) * geo.sc} cy={(geo.y1 - s.y_km + geo.step / 2) * geo.sc} r={13} />
                <text x={(s.x_km - geo.x0 + geo.step / 2) * geo.sc} y={(geo.y1 - s.y_km + geo.step / 2) * geo.sc + 4} textAnchor="middle" className="spot-n">{i + 1}</text></g>)}
              <text x={0} y={geo.H + 15}>0 km</text><text x={geo.W} y={geo.H + 15} textAnchor="end">{num((geo.W / geo.sc), 1)} km</text>
            </svg>
            <div className="legend"><span><i style={{ background: teal(0) }} />{num(geo.lo)} bbl/d</span><span><i style={{ background: teal(1) }} />{num(geo.hi)} bbl/d</span>
              <span>Circles: existing wells, sized by rate</span><span>Rings: ranked targets</span></div>
          </Panel>
          <Panel title="Ranked targets" flush>
            <table className="t"><thead><tr><th>#</th><th className="n">P50</th><th className="n">P90 to P10</th><th className="n">Beats field median</th></tr></thead>
              <tbody>{data.sweet_spots.map((s: any, i: number) => <tr key={i}><td><b>{i + 1}</b><div className="small muted">{s.x_km}, {s.y_km} km</div></td><td className="n">{num(s.p50_bpd)}</td>
                <td className="n small">{num(s.p90_bpd)} to {num(s.p10_bpd)}</td><td className="n">{s.p_beat_median >= 0.995 ? "over 99%" : pct(s.p_beat_median, 0)}</td></tr>)}</tbody></table>
            <p className="small muted" style={{ padding: "10px 14px", margin: 0 }}>At least 600 m from any well. Rates in bbl/d; the model is fitted on position and the seismic attribute at each well, so it is only as good as that attribute's link to reservoir quality.</p>
          </Panel>
        </div>
      </>}
    </div>
  );
}

function Catalogue({ fields, onLoad }: { fields: any[]; onLoad: () => void }) {
  const { me } = useSession();
  const { data, reload } = useApi<any[]>("/api/c/reservoir/catalogue");
  const [fid, setFid] = useState(fields[0]?.id || "");
  const analyst = can(me!.role, "analyst");
  return (
    <div className="stack">
      <Panel flush>
        {!data ? <Loading /> : !data.length ? <Empty title="Nothing catalogued yet">Every file you load is listed here with its fingerprint, so the team can see what exists.</Empty> :
          <div className="scroll"><table className="t"><thead><tr><th>Dataset</th><th>Kind</th><th>Well</th><th className="n">Rows</th><th>Contents</th><th>Loaded</th></tr></thead>
            <tbody>{data.map((d) => <tr key={d.id}><td><b>{d.name}</b><div className="small muted" title={d.sha256}>sha256 {d.sha256.slice(0, 12)}…</div></td><td>{wordify(d.kind)}</td><td>{d.well || "–"}</td>
              <td className="n">{num(d.rows)}</td>
              <td className="small">{d.meta?.curves ? `Curves ${d.meta.curves.join(", ")}` : ""}{d.meta?.petrophysics?.net_pay_m !== undefined ? `. Net pay ${d.meta.petrophysics.net_pay_m} m, φ ${d.meta.petrophysics.porosity}, Sw ${d.meta.petrophysics.sw}` : ""}{d.meta?.field || ""}</td>
              <td className="small">{date(d.uploaded_at)}<div className="muted">{d.uploaded_by}</div></td></tr>)}</tbody></table></div>}
      </Panel>
      {analyst && <Panel title="Load data">
        <div className="stack">
          <Upload path="/api/c/reservoir/las" label="Well log (LAS 2.0)" accept=".las,.LAS,.txt" onDone={() => { reload(); onLoad(); }} />
          <Upload path="/api/c/wells/upload" label="Well headers" onDone={() => { reload(); onLoad(); }} />
          <Upload path="/api/c/production/upload" label="Daily production" onDone={() => reload()} />
          <div className="row">
            <select style={{ width: 220 }} value={fid} onChange={(e) => setFid(e.target.value)} aria-label="Field for seismic grid">{fields.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</select>
            {fid && <Upload path="/api/c/reservoir/seismic/upload" label="Seismic attribute grid" extra={{ field_id: fid }} onDone={() => { reload(); onLoad(); }} />}
          </div>
        </div>
      </Panel>}
    </div>
  );
}

