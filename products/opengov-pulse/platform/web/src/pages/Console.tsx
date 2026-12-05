import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ModuleGate, PageHead } from "../components/Shell";
import { BarList, Copy, Empty, ErrorNote, Field, Figures, LineChart, Loading, Meter, Modal, Panel, Status, Tabs, Tag, useAction, useApi, useToast } from "../components/ui";
import { ago, api, date, money, num, pct } from "../lib/api";
import { can, useSession } from "../lib/session";
import { createChannelKey, decryptReport, unlockChannelKey } from "../lib/whistle";

const w = (role: string) => can(role, "analyst");
const KIND_LABEL: Record<string, string> = {
  above_market: "Above reference price", peer_price: "Above peer price", single_bidder: "Single bidder / direct award", contract_splitting: "Contract splitting",
  related_parties: "Related parties", new_vendor: "New vendor, large award", payment_irregular: "Payment irregularity", budget_drift: "Budget drift",
  statistical_outlier: "Statistical outlier", project_overrun: "Project overrun", debarred_vendor: "Debarred vendor",
};

// ================================================================== overview
export function Overview() {
  const { me } = useSession();
  const { data: o, loading, error } = useApi<any>("/api/c/overview");
  if (loading) return <Loading />;
  if (!o) return <ErrorNote error={error} />;
  const org = me!.org!;
  const empty = !o.agencies;
  const figs: { v: React.ReactNode; l: string; flag?: boolean }[] = [];
  if (o.budget) figs.push({ v: o.budget.utilisation != null ? pct(o.budget.utilisation, 0) : "–", l: "of released funds spent this year" });
  if (o.anomalies_open != null) figs.push({ v: num(o.anomalies_open), l: `open anomaly signals, ${money(o.amount_at_risk)} at risk`, flag: o.anomalies_open > 0 });
  if (o.grievances) figs.push({ v: o.grievances.closure_30d != null ? pct(o.grievances.closure_30d, 0) : "–", l: "of complaints fixed within 30 days", flag: (o.grievances.closure_30d ?? 1) < 0.8 });
  if (o.judicial) figs.push({ v: num(o.judicial.pending), l: `cases pending, ${o.judicial.avg_months_to_resolve ?? "–"} months average` });
  if (o.bills_active != null) figs.push({ v: num(o.bills_active), l: `active bills, ${o.comments_pending} comments to moderate`, flag: o.comments_pending > 0 });
  if (o.whistle_open != null) figs.push({ v: num(o.whistle_open), l: "whistleblower reports open" });
  figs.push({ v: num(o.missing_data), l: "datasets overdue from agencies", flag: o.missing_data > 0 });
  return (
    <div className="stack">
      <PageHead title={org.name} sub={`${o.jurisdictions} jurisdiction${o.jurisdictions === 1 ? "" : "s"}, ${o.agencies} agencies, ${o.modules.length} modules`}
        actions={<a className="btn" href={`/p/${org.slug}`} target="_blank" rel="noreferrer">View public portal</a>} />
      {empty && <div className="note warn row between"><span>No data yet. Load sample data or add your agencies to begin.</span><Link className="btn sm" to="/app/get-started">Get started</Link></div>}
      <Figures items={figs.slice(0, 5)} />
      {o.pulse && <Panel title="Procurement pulse, last 90 days" actions={<Link to="/app/executive" className="small">Review signals</Link>}>
        <LineChart height={200} series={[{ name: "Contracts awarded", color: "var(--ink)", points: o.pulse.map((p: any) => ({ x: p.date.slice(5), y: p.contracts })) },
          { name: "Flagged", color: "var(--alert)", points: o.pulse.map((p: any) => ({ x: p.date.slice(5), y: p.flags })) }]} />
      </Panel>}
      {o.budget && <Panel title={`Budget ${new Date().getFullYear()}`}>
        <Meter label="Released" value={o.budget.released} max={o.budget.appropriated} fmt={(v) => money(v)} />
        <Meter label="Spent" value={o.budget.actual} max={o.budget.appropriated} fmt={(v) => money(v)} />
        <p className="small muted">Appropriated {money(o.budget.appropriated)}</p>
      </Panel>}
    </div>
  );
}

// ================================================================== structure
export function Structure() {
  const { me } = useSession();
  const { data, reload } = useApi<any>("/api/c/structure");
  const { run } = useAction();
  const [a, setA] = useState({ code: "", name: "", arm: "executive", sector: "general", contact_email: "", grievance_sla_days: 30 });
  const [j, setJ] = useState({ code: "", name: "", level: "state" });
  const admin = can(me!.role, "admin");
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Agencies and regions" sub="Who publishes what, who answers complaints, and the places your portal covers." />
      <div className="cols wide-left">
        <Panel title={`Agencies (${data.agencies.length})`} flush>
          <table className="t"><thead><tr><th>Code</th><th>Agency</th><th>Arm</th><th>Sector</th><th className="n">Complaint deadline</th><th>Owes datasets</th></tr></thead>
            <tbody>{data.agencies.map((x: any) => <tr key={x.id}><td><code>{x.code}</code></td><td>{x.name}</td><td>{x.arm}</td><td>{x.sector}</td><td className="n">{x.grievance_sla_days} days</td>
              <td className="small">{(x.expected_datasets || []).map((d: any) => `${d.dataset} every ${d.cadence_days}d`).join(", ") || "–"}</td></tr>)}</tbody></table>
          {admin && <form className="pb" onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/c/agencies", { ...a, expected_datasets: a.arm === "executive" ? [{ dataset: "budget-execution", cadence_days: 31 }, { dataset: "contracts", cadence_days: 31 }] : [] }), "Agency saved"); reload(); }}>
            <div className="grid3">
              <Field label="Code"><input required value={a.code} onChange={(e) => setA({ ...a, code: e.target.value.toUpperCase() })} placeholder="MOH" /></Field>
              <Field label="Name"><input required value={a.name} onChange={(e) => setA({ ...a, name: e.target.value })} /></Field>
              <Field label="Arm"><select value={a.arm} onChange={(e) => setA({ ...a, arm: e.target.value })}><option>executive</option><option>legislative</option><option>judicial</option></select></Field>
              <Field label="Sector"><select value={a.sector} onChange={(e) => setA({ ...a, sector: e.target.value })}>{["general", "health", "education", "infrastructure", "defense"].map((x) => <option key={x}>{x}</option>)}</select></Field>
              <Field label="Complaint deadline (days)"><input type="number" value={a.grievance_sla_days} onChange={(e) => setA({ ...a, grievance_sla_days: +e.target.value })} /></Field>
              <Field label="Contact email"><input value={a.contact_email} onChange={(e) => setA({ ...a, contact_email: e.target.value })} /></Field>
            </div>
            <button className="btn">Add agency</button>
          </form>}
        </Panel>
        <Panel title="Jurisdictions" flush>
          <table className="t"><tbody>{data.jurisdictions.map((x: any) => <tr key={x.id}><td><code>{x.code}</code></td><td>{x.name}</td><td>{x.level}</td><td className="n">{num(x.population)}</td></tr>)}</tbody></table>
          {admin && <form className="pb row" onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/c/jurisdictions", j), "Added"); reload(); }}>
            <input required style={{ width: 70 }} placeholder="Code" value={j.code} onChange={(e) => setJ({ ...j, code: e.target.value.toUpperCase() })} />
            <input required style={{ width: 160 }} placeholder="Name" value={j.name} onChange={(e) => setJ({ ...j, name: e.target.value })} />
            <select style={{ width: 110 }} value={j.level} onChange={(e) => setJ({ ...j, level: e.target.value })}>{["country", "state", "lga", "city"].map((x) => <option key={x}>{x}</option>)}</select>
            <button className="btn sm">Add</button>
          </form>}
        </Panel>
      </div>
    </div>
  );
}

// ================================================================== executive
export function ExecutivePage() { return <ModuleGate id="executive"><Executive /></ModuleGate>; }
function Executive() {
  const { me } = useSession();
  const [tab, setTab] = useState<"signals" | "budget" | "contracts" | "vendors" | "load">("signals");
  const sig = useApi<any[]>("/api/c/executive/anomalies");
  const { busy, run } = useAction();
  const open = (sig.data || []).filter((a) => ["open", "under_review"].includes(a.status));
  return (
    <div className="stack">
      <PageHead title="Budget and procurement" sub="Budget execution by agency, every tender and contract, and the signals that need a human to look at them."
        actions={w(me!.role) && <button className="btn primary" disabled={busy} onClick={() => run(() => api.post("/api/c/executive/detect"), "Detection finished").then(sig.reload)}>{busy ? "Scanning…" : "Run detection"}</button>} />
      <Figures items={[
        { v: num(open.length), l: "signals to review", flag: open.length > 0 },
        { v: money(open.reduce((a, x) => a + x.amount_at_risk, 0)), l: "estimated amount at risk" },
        { v: num((sig.data || []).filter((a) => a.status === "confirmed").length), l: "confirmed" },
        { v: num((sig.data || []).filter((a) => a.published).length), l: "published to the portal" },
      ]} />
      <Tabs tabs={[{ id: "signals", label: "Anomaly signals" }, { id: "budget", label: "Budget execution" }, { id: "contracts", label: "Contracts" }, { id: "vendors", label: "Vendors" }, { id: "load", label: "Load data" }]} value={tab} onChange={setTab} />
      {tab === "signals" && <Signals rows={sig.data || []} reload={sig.reload} canWrite={w(me!.role)} />}
      {tab === "budget" && <Budget />}
      {tab === "contracts" && <Contracts />}
      {tab === "vendors" && <Vendors />}
      {tab === "load" && <Upload />}
    </div>
  );
}

function Signals({ rows, reload, canWrite }: { rows: any[]; reload: () => void; canWrite: boolean }) {
  const [f, setF] = useState("open");
  const [sel, setSel] = useState<any>(null);
  const [note, setNote] = useState("");
  const { run } = useAction();
  const shown = rows.filter((r) => f === "all" || (f === "open" ? ["open", "under_review"].includes(r.status) : r.status === f));
  const act = async (status: string, publish?: boolean) => { await run(() => api.post(`/api/c/executive/anomalies/${sel.id}`, { status, note, publish }), "Saved"); setSel(null); reload(); };
  return (
    <Panel flush title={<div className="seg">{["open", "confirmed", "dismissed", "all"].map((x) => <button key={x} aria-pressed={f === x} onClick={() => setF(x)}>{x}</button>)}</div>}>
      {!shown.length ? <Empty title="Nothing here" /> : <div className="scroll"><table className="t">
        <thead><tr><th className="n">Score</th><th>Signal</th><th>Type</th><th>Agency</th><th className="n">At risk</th><th>Status</th><th>Portal</th></tr></thead>
        <tbody>{shown.map((a) => (
          <tr key={a.id} className="click" onClick={() => { setSel(a); setNote(a.note || ""); }}>
            <td className="n"><b style={{ color: a.score >= 75 ? "var(--alert)" : "inherit" }}>{Math.round(a.score)}</b></td>
            <td style={{ maxWidth: 420 }}>{a.title}<div className="small muted">{a.reasons[0]}</div></td>
            <td><Tag>{KIND_LABEL[a.kind] || a.kind}</Tag></td><td className="small">{a.agency}</td><td className="n">{money(a.amount_at_risk)}</td>
            <td><Status s={a.status} /></td><td>{a.published ? <Tag tone="plum">public</Tag> : <span className="muted small">internal</span>}</td></tr>
        ))}</tbody></table></div>}
      {sel && <Modal wide title={sel.title} onClose={() => setSel(null)} footer={canWrite && <>
        <button className="btn ghost" onClick={() => act("dismissed")}>Dismiss</button>
        <button className="btn ghost" onClick={() => act("under_review")}>Mark under review</button>
        <button className="btn ghost" onClick={() => act(sel.status, !sel.published)}>{sel.published ? "Unpublish" : "Publish to portal"}</button>
        <button className="btn primary" onClick={() => act("confirmed", true)}>Confirm and publish</button></>}>
        <div className="row" style={{ marginBottom: 12 }}><Tag tone="red">score {Math.round(sel.score)}</Tag><Tag>{KIND_LABEL[sel.kind]}</Tag><Status s={sel.status} /><span className="small muted">detected {ago(sel.detected_at)}</span></div>
        <ul>{sel.reasons.map((r: string) => <li key={r}>{r}</li>)}</ul>
        <p className="small muted">Estimated amount at risk: {money(sel.amount_at_risk)}. A signal is an indicator for review, not a finding of wrongdoing.</p>
        <Field label="Reviewer note (internal, never published)"><textarea value={note} onChange={(e) => setNote(e.target.value)} disabled={!canWrite} /></Field>
      </Modal>}
    </Panel>
  );
}

function Budget() {
  const [year, setYear] = useState<number | null>(null);
  const { data } = useApi<any>(`/api/c/executive/budget${year ? `?year=${year}` : ""}`, [year]);
  if (!data) return <Loading />;
  if (!data.years.length) return <Panel><Empty title="No budget lines yet">Upload budget execution under Load data.</Empty></Panel>;
  return (
    <div className="stack">
      <div className="row"><select style={{ width: 120 }} value={data.year} onChange={(e) => setYear(+e.target.value)} aria-label="Year">{data.years.map((y: number) => <option key={y}>{y}</option>)}</select>
        <span className="muted small">Appropriated {money(data.totals.appropriated)} · released {money(data.totals.released)} · spent {money(data.totals.actual)}</span></div>
      <Panel title="Monthly execution"><LineChart height={220} yFmt={(v) => money(v)} series={[
        { name: "Released", color: "var(--primary)", points: data.by_month.map((m: any) => ({ x: m.period, y: m.released })) },
        { name: "Spent", color: "var(--ink)", points: data.by_month.map((m: any) => ({ x: m.period, y: m.actual })) }]} /></Panel>
      <Panel title="By agency" flush><table className="t">
        <thead><tr><th>Agency</th><th>Sector</th><th className="n">Appropriated</th><th className="n">Released</th><th className="n">Spent</th><th>Utilisation</th></tr></thead>
        <tbody>{data.by_agency.map((a: any) => <tr key={a.agency_id}><td>{a.agency}</td><td>{a.sector}</td><td className="n">{money(a.appropriated)}</td><td className="n">{money(a.released)}</td><td className="n">{money(a.actual)}</td>
          <td style={{ width: 200 }}><Meter label="" value={a.utilisation || 0} max={1.2} fmt={(v) => pct(v, 0)} /></td></tr>)}</tbody></table></Panel>
    </div>
  );
}

function Contracts() {
  const [q, setQ] = useState("");
  const [flagged, setFlagged] = useState(false);
  const { data } = useApi<any[]>(`/api/c/executive/contracts?q=${encodeURIComponent(q)}&min_score=${flagged ? 60 : 0}`, [q, flagged]);
  return (
    <Panel flush title={<div className="row"><input placeholder="Search title, reference or item" style={{ width: 280 }} value={q} onChange={(e) => setQ(e.target.value)} />
      <label className="check"><input type="checkbox" checked={flagged} onChange={(e) => setFlagged(e.target.checked)} />Flagged only</label></div>}>
      {!data ? <Loading /> : <div className="scroll"><table className="t">
        <thead><tr><th>Reference</th><th>Title</th><th>Agency</th><th>Vendor</th><th>Method</th><th className="n">Bids</th><th className="n">Value</th><th className="n">Score</th><th>Visibility</th></tr></thead>
        <tbody>{data.map((c) => <tr key={c.id}><td className="small"><code>{c.ref}</code></td><td style={{ maxWidth: 280 }}>{c.title}<div className="small muted">{date(c.awarded_at)}</div></td>
          <td className="small">{c.agency}</td><td className="small">{c.vendor}</td><td>{c.method}</td><td className="n">{c.bidders}</td><td className="n">{money(c.value)}</td>
          <td className="n">{c.anomaly_score ? <b style={{ color: c.anomaly_score >= 60 ? "var(--alert)" : "inherit" }}>{Math.round(c.anomaly_score)}</b> : ""}</td>
          <td>{c.classification === "restricted" ? <Tag tone="yellow">restricted</Tag> : <span className="small muted">public</span>}</td></tr>)}</tbody></table></div>}
    </Panel>
  );
}

function Vendors() {
  const { data } = useApi<any[]>("/api/c/executive/vendors");
  return (
    <Panel flush>{!data ? <Loading /> : <div className="scroll"><table className="t">
      <thead><tr><th>Vendor</th><th>Registration</th><th>Directors</th><th className="n">Contracts</th><th className="n">Value won</th><th>Flags</th></tr></thead>
      <tbody>{data.map((v) => <tr key={v.id}><td><b>{v.name}</b><div className="small muted">{v.address}</div></td><td className="small">{v.reg_no}<div className="muted">{date(v.registered_on)}</div></td>
        <td className="small">{(v.directors || []).join(", ")}</td><td className="n">{v.contracts}</td><td className="n">{money(v.value)}</td>
        <td>{v.debarred && <Tag tone="red">debarred</Tag>} {v.group_id && <Tag tone="yellow">related parties</Tag>} {v.rating != null && <Tag>rating {v.rating}</Tag>}</td></tr>)}</tbody></table></div>}
    </Panel>
  );
}

function Upload() {
  const { data } = useApi<any>("/api/c/executive/templates");
  const [kind, setKind] = useState("contracts");
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<any>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="cols">
      <Panel title="Upload a file">
        <form onSubmit={async (e) => { e.preventDefault(); if (!file) return; const fd = new FormData(); fd.append("kind", kind); fd.append("file", file); setRes(await run(() => api.form("/api/c/executive/upload", fd), "Loaded")); }}>
          <Field label="What is it?"><select value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(data).map(([k, v]: any) => <option key={k} value={k}>{v.title}</option>)}</select></Field>
          <Field label="File" hint="CSV, Excel or JSON. Agencies are matched by code (Agencies & regions)."><input type="file" accept=".csv,.xlsx,.xls,.json" onChange={(e) => setFile(e.target.files?.[0] || null)} /></Field>
          <button className="btn primary" disabled={!file || busy}>Load</button>
        </form>
        {res && <div className={`note ${res.errors.length ? "warn" : "good"}`} style={{ marginTop: 12 }}>{res.loaded} rows loaded{res.errors.length ? `, ${res.errors.length} rejected (first: row ${res.errors[0].row} ${res.errors[0].error})` : ""}. Run detection to refresh signals.</div>}
      </Panel>
      <Panel title="Columns">
        <p className="small muted">Download a template, fill it from your IFMIS or e-procurement export, and upload it. Or push rows to the API on a schedule.</p>
        {Object.entries(data).map(([k, v]: any) => <div key={k} style={{ marginBottom: 10 }}><b>{v.title}</b><div className="row"><code>{v.columns}</code>
          <button className="linkbtn small" onClick={() => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([v.columns + "\n"], { type: "text/csv" })); a.download = `${k}_template.csv`; a.click(); }}>template</button></div></div>)}
      </Panel>
    </div>
  );
}

// ================================================================== legislative
export function LegislativePage() { return <ModuleGate id="legislative"><Legislative /></ModuleGate>; }
function Legislative() {
  const { me } = useSession();
  const [tab, setTab] = useState<"bills" | "members" | "comments">("bills");
  const bills = useApi<any[]>("/api/c/legislative/bills");
  const comments = useApi<any[]>("/api/c/legislative/comments");
  const [open, setOpen] = useState<string | null>(null);
  const { run } = useAction();
  return (
    <div className="stack">
      <PageHead title="Bills and votes" sub="Every bill's journey, how members voted, who turns up, and what citizens said." />
      <Tabs tabs={[{ id: "bills", label: "Bills" }, { id: "members", label: "Members" }, { id: "comments", label: `Comments to moderate (${comments.data?.length ?? 0})` }]} value={tab} onChange={setTab} />
      {tab === "bills" && <Panel flush>{!bills.data ? <Loading /> : <table className="t">
        <thead><tr><th>Bill</th><th>Sponsor</th><th>Stage</th><th style={{ width: 160 }}>Progress</th><th>Status</th><th className="n">Comments</th></tr></thead>
        <tbody>{bills.data.map((b) => <tr key={b.id} className="click" onClick={() => setOpen(b.id)}><td><b>{b.title}</b><div className="small muted">{b.number} · last action {ago(b.last_action_at)}</div></td>
          <td className="small">{b.sponsor}<div className="muted">{b.sponsor_party}</div></td><td>{b.stage.replace(/_/g, " ")}</td><td><div className="bar"><i style={{ width: `${b.progress}%` }} /></div></td>
          <td><Status s={b.status} />{b.comments_open && <Tag tone="plum">open for comment</Tag>}</td><td className="n">{b.comments}</td></tr>)}</tbody></table>}</Panel>}
      {tab === "members" && <Members />}
      {tab === "comments" && <Panel flush>{!comments.data?.length ? <Empty title="Nothing to moderate" /> : <table className="t"><tbody>{comments.data.map((c) => (
        <tr key={c.id}><td style={{ maxWidth: 520 }}>{c.text}<div className="small muted">{c.bill} · {c.region} · {c.redactions} redaction{c.redactions === 1 ? "" : "s"}</div></td><td><Tag>{c.stance}</Tag></td>
          <td className="n">{w(me!.role) && <div className="row end"><button className="btn sm ghost" onClick={() => run(() => api.post(`/api/c/legislative/comments/${c.id}`, { status: "rejected" }), "Rejected").then(comments.reload)}>Reject</button>
            <button className="btn sm primary" onClick={() => run(() => api.post(`/api/c/legislative/comments/${c.id}`, { status: "published" }), "Published").then(comments.reload)}>Publish</button></div>}</td></tr>))}</tbody></table>}</Panel>}
      {open && <BillModal id={open} onClose={() => { setOpen(null); bills.reload(); }} canWrite={w(me!.role)} />}
    </div>
  );
}

const STAGES = ["introduced", "first_reading", "second_reading", "committee", "third_reading", "concurrence", "passed", "assent"];
function BillModal({ id, onClose, canWrite }: { id: string; onClose: () => void; canWrite: boolean }) {
  const { data, reload } = useApi<any>(`/api/c/legislative/bills/${id}`);
  const { run } = useAction();
  const [stage, setStage] = useState("");
  if (!data) return <Modal title="Bill" onClose={onClose}><Loading /></Modal>;
  const next = STAGES[STAGES.indexOf(data.stage) + 1];
  return (
    <Modal wide title={`${data.number}: ${data.title}`} onClose={onClose} footer={canWrite && data.status === "active" && <>
      <button className="btn ghost" onClick={() => run(() => api.patch(`/api/c/legislative/bills/${id}/comments?open=${!data.comments_open}`), "Updated").then(reload)}>{data.comments_open ? "Close public comment" : "Open public comment"}</button>
      <select style={{ width: 170 }} value={stage} onChange={(e) => setStage(e.target.value)} aria-label="Stage"><option value="">{next ? `Next: ${next.replace(/_/g, " ")}` : "Choose stage"}</option>
        {[...STAGES, "rejected", "withdrawn"].map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}</select>
      <button className="btn primary" onClick={() => run(() => api.post(`/api/c/legislative/bills/${id}/stage`, { stage: stage || next }), "Stage recorded").then(reload)}>Record stage</button></>}>
      <p>{data.summary}</p>
      <div className="stage-track" style={{ margin: "12px 0 4px" }}>{STAGES.map((s) => <i key={s} className={STAGES.indexOf(s) <= STAGES.indexOf(data.stage) ? "on" : ""} title={s} />)}</div>
      <p className="small muted">{data.stage.replace(/_/g, " ")} · sponsored by {data.sponsor}</p>
      {data.votes.map((v: any) => (
        <div key={v.stage + v.held_at} style={{ marginTop: 14 }}><b>{v.stage.replace(/_/g, " ")} vote, {date(v.held_at)}: {v.result}</b>
          <div className="vote-bar" style={{ margin: "6px 0" }}>{["yes", "no", "abstain", "absent"].map((k) => <span key={k} style={{ width: `${(v.tally[k] || 0) / v.members.length * 100}%`,
            background: { yes: "var(--good)", no: "var(--alert)", abstain: "var(--accent)", absent: "var(--line)" }[k] }} title={`${k}: ${v.tally[k] || 0}`} />)}</div>
          <div className="small">{Object.entries(v.tally).map(([k, n]) => `${n} ${k}`).join(" · ")}</div></div>))}
      <h3 style={{ margin: "16px 0 6px" }}>Public comment ({data.comments.length})</h3>
      <p className="small">{Object.entries(data.stance).map(([k, n]) => `${n} ${k}`).join(" · ") || "No comments yet"}</p>
    </Modal>
  );
}

function Members() {
  const { data } = useApi<any[]>("/api/c/legislative/members");
  return <Panel flush>{!data ? <Loading /> : <div className="scroll"><table className="t">
    <thead><tr><th>Member</th><th>Party</th><th>Constituency</th><th>Attendance</th><th className="n">Votes cast</th><th className="n">Missed</th></tr></thead>
    <tbody>{data.map((m) => <tr key={m.id}><td>{m.name}</td><td>{m.party}</td><td className="small">{m.constituency}</td>
      <td style={{ width: 220 }}><Meter label="" value={m.attendance || 0} fmt={(v) => pct(v, 0)} /></td><td className="n">{m.votes_cast}</td><td className="n">{m.votes_missed}</td></tr>)}</tbody></table></div>}</Panel>;
}

// ================================================================== judicial
export function JudicialPage() { return <ModuleGate id="judicial"><Judicial /></ModuleGate>; }
function Judicial() {
  const { me } = useSession();
  const { data } = useApi<any>("/api/c/judicial/performance");
  const [q, setQ] = useState("");
  const rul = useApi<any[]>(`/api/c/judicial/rulings?q=${encodeURIComponent(q)}`, [q]);
  const [add, setAdd] = useState(false);
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Courts and rulings" sub="Caseload, backlog and resolution times by court type, and rulings anonymised before publication."
        actions={w(me!.role) && <button className="btn" onClick={() => setAdd(true)}>Add a ruling</button>} />
      <Figures items={[{ v: num(data.pending), l: "cases pending" }, { v: `${data.avg_months_to_resolve ?? "–"} mo`, l: "average time to resolve (12 months)" },
        { v: data.disposal_rate != null ? pct(data.disposal_rate, 0) : "–", l: "disposal rate (cases closed vs filed)" }]} />
      <div className="cols">
        <Panel title="By court type" flush><table className="t"><thead><tr><th>Court type</th><th className="n">Pending</th><th className="n">Disposal rate</th><th className="n">Avg months</th><th className="n">Backlog (yrs)</th></tr></thead>
          <tbody>{data.by_court_type.map((r: any) => <tr key={r.court_type}><td>{r.court_type}</td><td className="n">{num(r.pending)}</td><td className="n">{pct(r.disposal_rate, 0)}</td><td className="n">{r.avg_months_to_resolve ?? "–"}</td><td className="n">{r.backlog_years ?? "–"}</td></tr>)}</tbody></table></Panel>
        <Panel title="Average months to resolve, by quarter"><LineChart height={220} series={[{ name: "Months", color: "var(--primary)", points: data.trend.map((t: any) => ({ x: t.quarter, y: t.avg_months })) }]} yFmt={(v) => v.toFixed(0)} /></Panel>
      </div>
      <Panel title="Courts" flush><table className="t"><thead><tr><th>Court</th><th className="n">Judges</th><th className="n">Pending</th><th className="n">Per judge</th><th className="n">Disposal</th><th className="n">Avg adjournments</th></tr></thead>
        <tbody>{data.by_court.map((r: any) => <tr key={r.court}><td>{r.court}<div className="small muted">{r.court_type}</div></td><td className="n">{r.judges}</td><td className="n">{num(r.pending)}</td><td className="n">{r.pending_per_judge}</td><td className="n">{pct(r.disposal_rate, 0)}</td><td className="n">{r.avg_adjournments ?? "–"}</td></tr>)}</tbody></table></Panel>
      <Panel flush title={<input placeholder="Search rulings" style={{ width: 280 }} value={q} onChange={(e) => setQ(e.target.value)} />}>
        <table className="t"><tbody>{(rul.data || []).map((r) => <tr key={r.id}><td style={{ maxWidth: 640 }}><b>{r.title}</b><div className="small muted">{r.court} · {r.judge} · {r.topic} · {date(r.delivered_at)}</div><div className="small">{r.excerpt}</div></td>
          <td>{new Date(r.publish_after) > new Date() ? <Tag tone="yellow">publishes {date(r.publish_after)}</Tag> : <Tag tone="green">public</Tag>}<div className="small muted">{r.redactions} redactions</div></td></tr>)}</tbody></table>
      </Panel>
      {add && <AddRuling courts={data.courts} onClose={() => { setAdd(false); rul.reload(); }} />}
    </div>
  );
}

function AddRuling({ courts, onClose }: { courts: any[]; onClose: () => void }) {
  const [f, setF] = useState({ court_id: courts[0]?.id || "", title: "", text: "", judge: "", topic: "", category: "civil" });
  const { run } = useAction();
  return (
    <Modal wide title="Add a ruling" onClose={onClose} footer={<button className="btn primary" onClick={async () => { const r = await run(() => api.post("/api/c/judicial/rulings", f)); if (r) onClose(); }}>Anonymise and save</button>}>
      <div className="grid3">
        <Field label="Court"><select value={f.court_id} onChange={(e) => setF({ ...f, court_id: e.target.value })}>{courts.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        <Field label="Category" hint="Family and juvenile rulings publish after the configured delay"><select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>{["civil", "criminal", "land", "commercial", "labour", "election", "family", "juvenile"].map((x) => <option key={x}>{x}</option>)}</select></Field>
        <Field label="Judge"><input value={f.judge} onChange={(e) => setF({ ...f, judge: e.target.value })} /></Field>
      </div>
      <Field label="Title (parties' names are reduced to initials)"><input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} placeholder="Ade Bello v Lagos State Government" /></Field>
      <Field label="Topic"><input value={f.topic} onChange={(e) => setF({ ...f, topic: e.target.value })} /></Field>
      <Field label="Text" hint="Names, phone numbers, ID numbers and addresses are redacted automatically"><textarea style={{ minHeight: 160 }} value={f.text} onChange={(e) => setF({ ...f, text: e.target.value })} /></Field>
    </Modal>
  );
}

// ================================================================== sectors
export function HealthPage() { return <ModuleGate id="health"><Health /></ModuleGate>; }
function Health() {
  const { data } = useApi<any>("/api/c/health");
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Health" sub="What drugs cost against reference prices, how full hospitals are, and how fast outbreaks get a response." />
      <Figures items={[{ v: num(data.flagged_items), l: "drugs bought above the reference band", flag: data.flagged_items > 0 }, { v: pct(data.avg_occupancy, 0), l: "average bed occupancy" },
        { v: data.median_response_hours != null ? `${data.median_response_hours} h` : "–", l: "median outbreak alert to response" }]} />
      <Panel title="Drug prices against reference" flush><table className="t"><thead><tr><th>Item</th><th className="n">Purchases</th><th className="n">Median paid</th><th className="n">Highest paid</th><th className="n">Reference</th><th className="n">Premium</th><th>Source</th></tr></thead>
        <tbody>{data.drug_prices.map((d: any) => <tr key={d.item}><td><b>{d.item}</b><div className="small muted">per {d.unit}</div></td><td className="n">{d.purchases}</td><td className="n">{money(d.median_paid)}</td>
          <td className="n" style={{ color: d.flagged ? "var(--alert)" : "inherit" }}>{money(d.max_paid)}</td><td className="n">{money(d.reference)}</td><td className="n">{d.premium_pct != null ? `${d.premium_pct > 0 ? "+" : ""}${d.premium_pct}%` : "–"}</td><td className="small muted">{d.reference_source}</td></tr>)}</tbody></table></Panel>
      <div className="cols">
        <Panel title="Facilities" flush><div className="scroll" style={{ maxHeight: 380 }}><table className="t"><thead><tr><th>Facility</th><th className="n">Beds</th><th className="n">Occupancy</th><th className="n">Doctors</th><th className="n">Beds per doctor</th></tr></thead>
          <tbody>{data.facilities.map((f: any) => <tr key={f.name}><td>{f.name}<div className="small muted">{f.region}</div></td><td className="n">{f.beds}</td><td className="n">{pct(f.occupancy, 0)}</td><td className="n">{f.doctors ?? "–"}</td><td className="n">{f.beds_per_doctor ?? "–"}</td></tr>)}</tbody></table></div></Panel>
        <Panel title="Outbreak response" flush><table className="t"><thead><tr><th>Disease</th><th>Region</th><th>Alert</th><th className="n">Response</th><th className="n">Cases</th></tr></thead>
          <tbody>{data.outbreaks.map((o: any, i: number) => <tr key={i}><td>{o.disease}</td><td>{o.region}</td><td>{date(o.alerted_at)}</td><td className="n" style={{ color: (o.response_hours ?? 0) > 72 ? "var(--alert)" : "inherit" }}>{o.response_hours ?? "–"} h</td><td className="n">{o.cases}</td></tr>)}</tbody></table></Panel>
      </div>
    </div>
  );
}

export function EducationPage() { return <ModuleGate id="education"><Education /></ModuleGate>; }
function Education() {
  const { data } = useApi<any>("/api/c/education");
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Education" sub={`Funding, staffing and results by region for ${data.period ?? "the latest term"}. Teacher attendance is published only for groups of ${data.min_group_size} or more schools.`} />
      <Panel title="By region" flush><table className="t"><thead><tr><th>Region</th><th className="n">Schools</th><th className="n">Students</th><th className="n">Funding per student</th><th className="n">Pupils per teacher</th><th className="n">Teacher attendance</th><th className="n">Pass rate</th><th className="n">Infrastructure (1-5)</th></tr></thead>
        <tbody>{data.regions.map((r: any) => <tr key={r.region}><td>{r.region}</td><td className="n">{r.schools}</td><td className="n">{num(r.students)}</td><td className="n">{money(r.funding_per_student)}</td><td className="n">{r.pupil_teacher_ratio}</td>
          <td className="n">{r.suppressed ? <span className="muted small">suppressed</span> : pct(r.teacher_attendance, 0)}</td><td className="n">{pct(r.pass_rate, 0)}</td><td className="n">{r.infra_score}</td></tr>)}</tbody></table></Panel>
      <div className="cols">
        <Panel title="Funding per student"><BarList items={data.regions.map((r: any) => ({ label: r.region, value: r.funding_per_student || 0 }))} fmt={(v) => money(v)} color="var(--primary)" /></Panel>
        <Panel title="Exam pass rate by term"><LineChart height={200} series={[{ name: "Pass rate", color: "var(--primary)", points: data.pass_rate_trend.map((t: any) => ({ x: t.period, y: (t.pass_rate || 0) * 100 })) }]} yFmt={(v) => `${v.toFixed(0)}%`} /></Panel>
      </div>
    </div>
  );
}

function ProjectsView({ data }: { data: any }) {
  return (
    <>
      <Figures items={[{ v: num(data.projects.length), l: "projects" }, { v: money(data.budget), l: "total budget" }, { v: money(data.spent), l: "spent to date" },
        { v: num(data.flagged), l: "over budget or behind schedule", flag: data.flagged > 0 }, { v: data.avg_delay_days != null ? `${data.avg_delay_days} d` : "–", l: "average forecast delay" }]} />
      <Panel title="Projects" flush><div className="scroll"><table className="t"><thead><tr><th>Project</th><th>Contractor</th><th className="n">Budget</th><th className="n">Cost overrun</th><th>Progress vs plan</th><th className="n">Delay</th><th>Status</th></tr></thead>
        <tbody>{data.projects.map((p: any) => <tr key={p.id}><td style={{ maxWidth: 300 }}>{p.flag && <Tag tone="red">flag</Tag>} {p.name}<div className="small muted">{p.region} · {p.agency}</div></td><td className="small">{p.contractor}</td>
          <td className="n">{money(p.budget)}</td><td className="n" style={{ color: p.cost_overrun_pct > 20 ? "var(--alert)" : "inherit" }}>{p.cost_overrun_pct > 0 ? "+" : ""}{p.cost_overrun_pct}%</td>
          <td style={{ width: 200 }}><div className="bar" style={{ position: "relative" }}><i style={{ width: `${p.progress_pct}%` }} /><span style={{ position: "absolute", left: `${p.expected_progress}%`, top: -3, width: 2, height: 14, background: "var(--ink)" }} /></div>
            <span className="small muted">{p.progress_pct}% done, {p.expected_progress}% expected</span></td><td className="n">{p.forecast_delay_days} d</td><td><Status s={p.status} /></td></tr>)}</tbody></table></div></Panel>
      {data.contractors?.length > 0 && <Panel title="Contractor ratings (on time 40%, on budget 35%, inspection quality 25%)"><BarList items={data.contractors.slice(0, 12).map((c: any) => ({ label: c.contractor, value: c.rating }))} fmt={(v) => v.toFixed(1)} color="var(--primary)" /></Panel>}
    </>
  );
}

export function InfrastructurePage() { return <ModuleGate id="infrastructure"><Infra /></ModuleGate>; }
function Infra() {
  const { data } = useApi<any>("/api/c/infrastructure");
  return <div className="stack"><PageHead title="Infrastructure" sub="Timelines, cost overruns and contractor performance for every capital project." />{data ? <ProjectsView data={data} /> : <Loading />}</div>;
}

export function DefensePage() { return <ModuleGate id="defense"><Defense /></ModuleGate>; }
function Defense() {
  const { me } = useSession();
  const { data, reload } = useApi<any>("/api/c/defense");
  const [f, setF] = useState({ title: "", body: "", publish: false });
  const { run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Defence oversight" sub="Non-classified procurement and committee oversight reports. Restricted contracts stay in this console and are never published." />
      <ProjectsView data={data} />
      <Panel title="Defence contracts" flush><table className="t"><tbody>{data.contracts.map((c: any) => <tr key={c.id}><td>{c.title}<div className="small muted">{c.ref} · {c.vendor}</div></td><td className="n">{money(c.value)}</td>
        <td>{c.classification === "restricted" ? <Tag tone="yellow">restricted, not published</Tag> : <Tag>public</Tag>}</td></tr>)}</tbody></table></Panel>
      <Panel title="Oversight reports">
        <table className="t"><tbody>{data.reports.map((r: any) => <tr key={r.id}><td><b>{r.title}</b><div className="small muted">{r.redactions} redactions · {date(r.created_at)}</div></td><td>{r.published ? <Tag tone="green">published</Tag> : <Tag>draft</Tag>}</td></tr>)}</tbody></table>
        {w(me!.role) && <form style={{ marginTop: 14 }} onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/c/documents", { kind: "oversight_report", sector: "defense", ...f }), "Report saved and redacted"); setF({ title: "", body: "", publish: false }); reload(); }}>
          <Field label="Title"><input required value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="Report text" hint="Personal data is redacted automatically. Do not paste classified material."><textarea value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></Field>
          <label className="check" style={{ marginBottom: 12 }}><input type="checkbox" checked={f.publish} onChange={(e) => setF({ ...f, publish: e.target.checked })} />Publish on the portal now</label>
          <button className="btn">Add report</button>
        </form>}
      </Panel>
    </div>
  );
}

// ================================================================== grievances
export function GrievancesPage() { return <ModuleGate id="grievances"><Grievances /></ModuleGate>; }
function Grievances() {
  const { me } = useSession();
  const [st, setSt] = useState("open");
  const { data, reload } = useApi<any>(`/api/c/grievances?status=${st}`, [st]);
  const structure = useApi<any>("/api/c/structure");
  const [sel, setSel] = useState<any>(null);
  const [u, setU] = useState({ status: "", note: "", public_note: "", agency_id: "" });
  const { run } = useAction();
  if (!data) return <Loading />;
  const s = data.stats;
  return (
    <div className="stack">
      <PageHead title="Grievances" sub="Complaints from the web, SMS and USSD, routed to agencies and tracked publicly against their deadlines." />
      <Figures items={[{ v: num(s.open), l: "open" }, { v: num(s.overdue), l: "past deadline", flag: s.overdue > 0 }, { v: pct(s.closure_30d, 0), l: "fixed within 30 days (target 80%)", flag: (s.closure_30d ?? 1) < 0.8 },
        { v: s.avg_days_to_fix != null ? `${s.avg_days_to_fix} d` : "–", l: "average time to fix" }, { v: Object.entries(s.by_channel).map(([k, n]) => `${n} ${k}`).join(" · "), l: "by channel" }]} />
      <Panel title="By agency" flush><table className="t"><thead><tr><th>Agency</th><th className="n">Received</th><th className="n">Open</th><th className="n">Overdue</th><th className="n">Within 30 days</th><th className="n">Avg days to fix</th></tr></thead>
        <tbody>{s.by_agency.map((a: any) => <tr key={a.agency}><td>{a.agency}</td><td className="n">{a.received}</td><td className="n">{a.open}</td><td className="n" style={{ color: a.overdue ? "var(--alert)" : "inherit" }}>{a.overdue}</td><td className="n">{pct(a.within_30_days, 0)}</td><td className="n">{a.avg_days_to_fix ?? "–"}</td></tr>)}</tbody></table></Panel>
      <Panel flush title={<div className="seg">{["open", "received", "in_progress", "resolved", "rejected", ""].map((x) => <button key={x} aria-pressed={st === x} onClick={() => setSt(x)}>{x ? x.replace("_", " ") : "all"}</button>)}</div>}>
        <div className="scroll"><table className="t"><thead><tr><th>Code</th><th>Complaint</th><th>Agency</th><th>Channel</th><th>Status</th><th>Due</th></tr></thead>
          <tbody>{data.items.map((g: any) => <tr key={g.id} className="click" onClick={() => { setSel(g); setU({ status: "", note: "", public_note: "", agency_id: g.agency_id || "" }); }}>
            <td><code>{g.code}</code></td><td style={{ maxWidth: 420 }}>{g.description}<div className="small muted">{g.category} · {ago(g.created_at)}</div></td><td className="small">{g.agency}</td><td>{g.channel}</td>
            <td><Status s={g.status} /></td><td>{g.overdue ? <Tag tone="red">overdue</Tag> : <span className="small">{date(g.due_at)}</span>}</td></tr>)}</tbody></table></div>
      </Panel>
      {sel && <Modal title={`Complaint ${sel.code}`} onClose={() => setSel(null)} footer={w(me!.role) && <button className="btn primary" onClick={async () => { await run(() => api.patch(`/api/c/grievances/${sel.id}`, u), "Updated"); setSel(null); reload(); }}>Save</button>}>
        <p style={{ fontSize: 15.5 }}>{sel.description}</p>
        <div className="grid2">
          <Field label="Status"><select value={u.status} onChange={(e) => setU({ ...u, status: e.target.value })}><option value="">Keep: {sel.status.replace("_", " ")}</option>{["acknowledged", "in_progress", "resolved", "closed", "rejected"].map((x) => <option key={x} value={x}>{x.replace("_", " ")}</option>)}</select></Field>
          <Field label="Agency"><select value={u.agency_id} onChange={(e) => setU({ ...u, agency_id: e.target.value })}>{structure.data?.agencies.map((a: any) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
        </div>
        <Field label="Message to the citizen (public on the tracker)"><input value={u.public_note} onChange={(e) => setU({ ...u, public_note: e.target.value })} placeholder="Engineers visited on Tuesday; supply restored." /></Field>
        <Field label="Internal note"><textarea value={u.note} onChange={(e) => setU({ ...u, note: e.target.value })} /></Field>
        <table className="t"><tbody>{sel.history.map((h: any, i: number) => <tr key={i}><td className="small muted">{date(h.at)}</td><td>{h.status}</td><td className="small">{h.public_note || h.note}</td></tr>)}</tbody></table>
      </Modal>}
    </div>
  );
}

// ================================================================== whistleblower (decryption happens only in this browser)
export function WhistlePage() { return <ModuleGate id="whistleblower"><Whistle /></ModuleGate>; }
function Whistle() {
  const { me } = useSession();
  const key = useApi<any>("/api/c/whistle/key");
  const toast = useToast();
  const [pass, setPass] = useState("");
  const [pass2, setPass2] = useState("");
  const [priv, setPriv] = useState<CryptoKey | null>(null);
  const [reports, setReports] = useState<any[] | null>(null);
  const [plain, setPlain] = useState<Record<string, any>>({});
  const [busy, setBusy] = useState(false);
  const { run } = useAction();
  const isAdmin = ["owner", "admin"].includes(me!.role) || me!.user!.is_superadmin;
  async function create() {
    if (pass.length < 14 || pass !== pass2) return toast("Use a passphrase of at least 14 characters, typed the same twice", true);
    setBusy(true);
    try {
      const k = await createChannelKey(pass);
      await api.post("/api/c/whistle/key", k);
      toast("Channel key created. Share the passphrase only with your investigators, offline.");
      setPass(""); setPass2(""); key.reload();
    } catch (e: any) { toast(e.message, true); } finally { setBusy(false); }
  }
  async function unlock() {
    setBusy(true);
    try {
      const pk = await unlockChannelKey(key.data.wrapped_private_key, pass);
      const rs = await api.get<any[]>("/api/c/whistle/reports");
      const out: Record<string, any> = {};
      for (const r of rs) {
        try { out[r.id] = r.key_id === key.data.id ? await decryptReport(pk, r.envelope) : { error: "Encrypted with an earlier key" }; } catch { out[r.id] = { error: "Could not decrypt" }; }
      }
      setPriv(pk); setReports(rs); setPlain(out); setPass("");
    } catch (e: any) { toast(e.message, true); } finally { setBusy(false); }
  }
  if (key.loading) return <Loading />;
  if (!["owner", "admin", "investigator"].includes(me!.role) && !me!.user!.is_superadmin) return <div className="stack"><PageHead title="Whistleblower channel" /><div className="note">Only investigators, admins and owners can open whistleblower reports.</div></div>;
  const hasKey = key.data && key.data.id;
  return (
    <div className="stack" style={{ maxWidth: 1000 }}>
      <PageHead title="Whistleblower channel" sub="Reports are encrypted in the reporter's browser with your channel's public key. Only someone with the passphrase can read them, and only in their own browser. No IP addresses or exact times are kept." />
      {!hasKey ? (isAdmin ? <Panel title="Set up the secure channel">
        <p>Choose a long passphrase. It never leaves this browser and cannot be recovered: if it's lost, reports sent before then can't be read. Store it in your organisation's secrets vault.</p>
        <div className="grid2"><Field label="Passphrase"><input type="password" value={pass} onChange={(e) => setPass(e.target.value)} autoComplete="new-password" /></Field>
          <Field label="Type it again"><input type="password" value={pass2} onChange={(e) => setPass2(e.target.value)} autoComplete="new-password" /></Field></div>
        <button className="btn primary" disabled={busy} onClick={create}>{busy ? "Generating keys…" : "Create channel key"}</button>
      </Panel> : <div className="note warn">An owner or admin must set up the channel key first.</div>) : !priv ? (
        <Panel title="Unlock reports">
          <p className="small muted">Key fingerprint <code>{key.data.fingerprint}</code>, created {date(key.data.created_at)}.</p>
          <form className="row" onSubmit={(e) => { e.preventDefault(); unlock(); }}>
            <input type="password" style={{ maxWidth: 360 }} placeholder="Channel passphrase" value={pass} onChange={(e) => setPass(e.target.value)} autoComplete="current-password" />
            <button className="btn primary" disabled={busy}>{busy ? "Decrypting…" : "Unlock"}</button>
          </form>
        </Panel>) : (
        <Panel title={`Reports (${reports?.length ?? 0})`} actions={<button className="btn sm ghost" onClick={() => { setPriv(null); setReports(null); setPlain({}); }}>Lock</button>}>
          {!reports?.length ? <Empty title="No reports yet" /> : reports.map((r) => {
            const p = plain[r.id] || {};
            return (
              <div key={r.id} className="secure" style={{ marginBottom: 14 }}>
                <div className="row between"><div className="row"><b className="refcode" style={{ fontSize: 16 }}>{r.ref}</b><Tag>{r.category}</Tag><Status s={r.status} /><span className="small muted">received {r.day}</span></div>
                  <select style={{ width: 170 }} value={r.status} onChange={async (e) => { const msg = prompt("Message the reporter will see when they check status:", "") ?? ""; await run(() => api.post(`/api/c/whistle/reports/${r.id}`, { status: e.target.value, message: msg }), "Updated"); setReports(await api.get("/api/c/whistle/reports")); }}>
                    {["received", "triage", "investigating", "referred", "closed"].map((s) => <option key={s}>{s}</option>)}</select></div>
                {p.error ? <p className="err">{p.error}</p> : <>
                  {p.agency && <p className="small muted">About: {p.agency} {p.when ? `· when: ${p.when}` : ""}</p>}
                  <p style={{ whiteSpace: "pre-wrap" }}>{p.details}</p>
                  {p.evidence?.length > 0 && <div className="row">{p.evidence.map((ev: any) => <a key={ev.name} className="btn sm ghost" download={ev.name} href={`data:${ev.type || "application/octet-stream"};base64,${ev.data}`}>{ev.name}</a>)}</div>}
                  {p.contact && <p className="small">Reporter offered a contact: <code>{p.contact}</code></p>}
                </>}
              </div>);
          })}
        </Panel>)}
    </div>
  );
}

// ================================================================== scorecard
export function ScorecardPage() { return <ModuleGate id="scorecard"><Scorecard /></ModuleGate>; }
function Scorecard() {
  const { me } = useSession();
  const { data, reload } = useApi<any>("/api/c/scorecard");
  const [f, setF] = useState({ title: "", period: "", questions: "How satisfied are you with water supply?\nHow reliable is electricity in your area?" });
  const { run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Citizen scorecard" sub="Ratings from 1 (very poor) to 5 (very good) by web and USSD. Regions with fewer responses than the minimum are suppressed." />
      {data.surveys.map((sv: any) => (
        <Panel key={sv.id} title={<div className="row"><h3>{sv.title}</h3>{sv.active && <Tag tone="green">live</Tag>}<span className="small muted">{num(sv.responses)} responses · {Object.entries(sv.channels).map(([k, n]) => `${n} ${k}`).join(", ")}</span></div>} flush>
          <table className="t"><thead><tr><th>Region</th><th className="n">Responses</th>{sv.questions.map((q: any) => <th key={q.id} className="n" title={q.text}>{q.text.length > 30 ? q.text.slice(0, 28) + "…" : q.text}</th>)}</tr></thead>
            <tbody>{sv.overall && <tr><td><b>All regions</b></td><td className="n">{sv.responses}</td>{sv.questions.map((q: any) => <td key={q.id} className="n"><b>{sv.overall[q.id]?.toFixed(1) ?? "–"}</b></td>)}</tr>}
              {sv.regions.map((r: any) => <tr key={r.region}><td>{r.region}</td><td className="n">{r.responses}</td>{sv.questions.map((q: any) => <td key={q.id} className="n">{r.suppressed ? <span className="muted small">suppressed</span> : r.scores[q.id]?.toFixed(1)}</td>)}</tr>)}</tbody></table>
        </Panel>))}
      {w(me!.role) && <Panel title="Start a new survey">
        <p className="small muted">Starting a survey closes the current one. Keep it to four questions or fewer so USSD sessions stay short.</p>
        <div className="grid2"><Field label="Title"><input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field><Field label="Period"><input value={f.period} onChange={(e) => setF({ ...f, period: e.target.value })} placeholder="2027-Q1" /></Field></div>
        <Field label="Questions, one per line"><textarea value={f.questions} onChange={(e) => setF({ ...f, questions: e.target.value })} /></Field>
        <button className="btn" onClick={() => run(() => api.post("/api/c/scorecard/surveys", { title: f.title, period: f.period, questions: f.questions.split("\n").filter(Boolean) }), "Survey started").then(reload)}>Start survey</button>
      </Panel>}
    </div>
  );
}

// ================================================================== open data
export function OpenDataPage() {
  const { me } = useSession();
  const { data, reload } = useApi<any>("/api/c/opendata");
  const { run, busy } = useAction();
  const [ver, setVer] = useState<Record<string, any>>({});
  if (!data) return <Loading />;
  const slug = me!.org!.slug;
  const admin = can(me!.role, "admin");
  return (
    <div className="stack">
      <PageHead title="Open data" sub="What you publish, how fresh it is, and proof it hasn't been altered since. Every publication is hashed onto a chain anyone can check." />
      <div className={`note ${data.chain.valid ? "good" : "bad"}`}>{data.chain.valid ? <>Publication chain intact: {data.chain.versions} publications. Head <code>{(data.chain.head || "").slice(0, 20)}…</code></> : `Chain broken at ${data.chain.broken_at}. Contact support.`}</div>
      <Panel title="Datasets" flush><table className="t">
        <thead><tr><th>Dataset</th><th className="n">Version</th><th className="n">Rows</th><th>Published</th><th className="n">Freshness</th><th className="n">Reliability</th><th className="n">Flags</th><th /></tr></thead>
        <tbody>{data.catalogue.map((d: any) => <tr key={d.slug}><td><b>{d.title}</b><div className="small muted"><code>{d.slug}</code> · every {d.cadence_days} days</div>
          {ver[d.slug] && <div className={`small ${ver[d.slug].matches_published ? "ok" : "err"}`}>{ver[d.slug].matches_published ? "Current data matches the published hash" : "Data has changed since publication: republish or investigate"}</div>}</td>
          <td className="n">{d.version || "–"}</td><td className="n">{num(d.rows)}</td><td>{d.published_at ? ago(d.published_at) : <Tag tone="yellow">never</Tag>}</td>
          <td className="n">{pct(d.freshness, 0)}</td><td className="n">{d.reliability != null ? pct(d.reliability, 0) : "–"}</td><td className="n">{d.open_flags}</td>
          <td className="n"><div className="row end"><button className="btn sm ghost" onClick={async () => setVer({ ...ver, [d.slug]: await api.get(`/api/c/opendata/${d.slug}/verify`) })}>Verify</button>
            {admin && <button className="btn sm" disabled={busy} onClick={() => run(() => api.post(`/api/c/opendata/${d.slug}/publish`), "Published").then(reload)}>Publish</button>}</div></td></tr>)}</tbody></table></Panel>
      <div className="cols">
        <Panel title="Missing-data red flags" flush>{!data.missing.length ? <Empty title="Every agency is up to date" /> : <table className="t"><tbody>{data.missing.map((m: any, i: number) =>
          <tr key={i}><td>{m.agency}</td><td className="small">{m.title}</td><td>{m.never_published ? <Tag tone="red">never published</Tag> : <Tag tone="yellow">{m.days_since} days old</Tag>}</td></tr>)}</tbody></table>}</Panel>
        <Panel title="Open data API">
          {data.public_api ? <><p className="small">Anyone can call these without a key (rate-limited). Give researchers and newsrooms an API key for higher limits.</p>
            <dl className="kv small" style={{ gridTemplateColumns: "120px 1fr" }}><dt>Catalogue</dt><dd><code>{location.origin}/api/v1/{slug}/datasets</code></dd>
              <dt>A dataset</dt><dd><code>/api/v1/{slug}/datasets/contracts?format=csv</code></dd><dt>Spending</dt><dd><code>/api/v1/{slug}/executive/spending?department=health&year=2026</code></dd>
              <dt>Verify</dt><dd><code>/api/v1/{slug}/verify/contracts</code></dd></dl></>
            : <p className="muted">The public API is part of National and Sovereign. Citizens can still see your datasets on the portal.</p>}
        </Panel>
      </div>
      <Panel title="Community flags" flush>{!data.flags.length ? <Empty title="No records flagged by the public" /> : <table className="t"><tbody>{data.flags.map((f: any) => (
        <tr key={f.id}><td><code>{f.dataset}</code> · {f.record_id}<div className="small">{f.reason}</div></td><td><Status s={f.status === "upheld" ? "confirmed" : f.status} /></td>
          <td className="n">{f.status === "open" && w(me!.role) && <div className="row end"><button className="btn sm ghost" onClick={() => run(() => api.post(`/api/c/opendata/flags/${f.id}`, { status: "rejected" }), "Rejected").then(reload)}>Reject</button>
            <button className="btn sm" onClick={() => run(() => api.post(`/api/c/opendata/flags/${f.id}`, { status: "upheld", resolution: "Corrected" }), "Upheld").then(reload)}>Uphold</button></div>}</td></tr>))}</tbody></table>}</Panel>
    </div>
  );
}

// ================================================================== governance
export function GovernancePage() { return <ModuleGate id="governance"><Governance /></ModuleGate>; }
function Governance() {
  const { me } = useSession();
  const { data, reload } = useApi<any>("/api/c/governance");
  const [d, setD] = useState({ kind: "board_decision", title: "", body: "", publish: true });
  const { run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Independent governance" sub="The board that oversees this platform, its decisions, and the annual independent audit. All published on the portal." />
      <Panel title="Board" flush><table className="t"><thead><tr><th>Member</th><th>Seat</th><th>Vote</th><th>Term ends</th></tr></thead>
        <tbody>{data.board.map((b: any) => <tr key={b.id}><td>{b.name}</td><td>{b.seat.replace(/_/g, " ")}</td><td>{b.voting ? "voting" : <span className="muted">non-voting</span>}</td><td>{date(b.term_end)}</td></tr>)}</tbody></table></Panel>
      <Panel title="Decisions and audits">
        <table className="t"><tbody>{data.documents.map((x: any) => <tr key={x.id}><td><b>{x.title}</b><div className="small">{x.body.slice(0, 220)}</div></td><td><Tag>{x.kind.replace("_", " ")}</Tag></td><td>{date(x.published_at)}</td></tr>)}</tbody></table>
        {can(me!.role, "admin") && <form style={{ marginTop: 14 }} onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/c/documents", d), "Published"); setD({ ...d, title: "", body: "" }); reload(); }}>
          <div className="grid2"><Field label="Type"><select value={d.kind} onChange={(e) => setD({ ...d, kind: e.target.value })}><option value="board_decision">Board decision</option><option value="audit_report">Audit report</option></select></Field>
            <Field label="Title"><input required value={d.title} onChange={(e) => setD({ ...d, title: e.target.value })} /></Field></div>
          <Field label="Text"><textarea value={d.body} onChange={(e) => setD({ ...d, body: e.target.value })} /></Field>
          <button className="btn">Publish</button>
        </form>}
      </Panel>
    </div>
  );
}
