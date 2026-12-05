import React, { createContext, useContext, useEffect, useMemo, useState } from "react";
import { Link, NavLink, Outlet, useParams } from "react-router-dom";
import { PulseMark } from "../components/icons";
import { BarList, Empty, Field, LineChart, Loading, Meter, Modal, Status, Tag, useApi } from "../components/ui";
import { api, date, money, num, pct } from "../lib/api";
import { encryptReport, fileToBase64 } from "../lib/whistle";

const PCtx = createContext<any>(null);
const usePortal = () => useContext(PCtx);
const pub = (slug: string, path = "") => `/api/public/${slug}${path}`;

export function PortalLayout() {
  const { slug = "" } = useParams();
  const { data, error } = useApi<any>(pub(slug), [slug]);
  useEffect(() => { if (data?.name) document.title = `${data.name} · Open government portal`; }, [data]);
  if (error) return <div className="wrap" style={{ padding: 60 }}><h1>Portal not found</h1><p className="muted">{error}</p></div>;
  if (!data) return <Loading label="Opening portal" />;
  const has = (m: string) => data.modules.some((x: any) => x.id === m);
  const style = data.brand_color ? ({ "--primary": data.brand_color, "--primary-ink": data.brand_color } as React.CSSProperties) : undefined;
  const sectors = ["health", "education", "infrastructure", "defense"].filter(has);
  return (
    <PCtx.Provider value={{ ...data, has }}>
      <div className="portal" style={style}>
        <header className="portal-top">
          <div className="wrap bar-1">
            <Link to={`/p/${slug}`} className="brand" style={{ padding: 0 }}>
              {data.logo_url ? <img src={data.logo_url} alt="" style={{ height: 32 }} /> : <PulseMark />}
              <span><b>{data.name}</b><small>Open government portal</small></span>
            </Link>
            <span className="grow" />
            {has("whistleblower") && <Link className="btn" to={`/p/${slug}/report`}>Report wrongdoing</Link>}
          </div>
          <div className="wrap">
            <nav aria-label="Portal">
              <NavLink to={`/p/${slug}`} end>Overview</NavLink>
              {has("executive") && <NavLink to={`/p/${slug}/spending`}>Spending</NavLink>}
              {has("legislative") && <NavLink to={`/p/${slug}/laws`}>Laws</NavLink>}
              {has("judicial") && <NavLink to={`/p/${slug}/courts`}>Courts</NavLink>}
              {sectors.map((s) => <NavLink key={s} to={`/p/${slug}/sector/${s}`}>{{ health: "Health", education: "Education", infrastructure: "Projects", defense: "Defence" }[s]}</NavLink>)}
              {has("grievances") && <NavLink to={`/p/${slug}/complaints`}>Complaints</NavLink>}
              {has("scorecard") && <NavLink to={`/p/${slug}/rate`}>Rate services</NavLink>}
              <NavLink to={`/p/${slug}/data`}>Open data</NavLink>
              {has("governance") && <NavLink to={`/p/${slug}/governance`}>About</NavLink>}
            </nav>
          </div>
        </header>
        <main className="wrap"><Outlet /></main>
        <footer className="site-foot"><div className="wrap row between">
          <span>{data.name}. Data published under CC BY 4.0. Personal information is removed before publication.</span>
          <span className="small">Powered by OpenGov Pulse</span></div></footer>
      </div>
    </PCtx.Provider>
  );
}

// ------------------------------------------------------------------ home with the pulse
export function PortalHome() {
  const p = usePortal();
  const pulse = useApi<any[]>(p.has("executive") ? pub(p.slug, "/pulse?days=180") : null);
  const flags = useApi<any[]>(p.has("executive") ? pub(p.slug, "/anomalies") : null);
  const grouped = useMemo(() => {
    const m = new Map<string, any>();
    for (const a of flags.data || []) {
      const g = m.get(a.title);
      if (g) { g.count += 1; g.at_risk += a.amount_at_risk || 0; g.score = Math.max(g.score, a.score); }
      else m.set(a.title, { ...a, count: 1, at_risk: a.amount_at_risk || 0 });
    }
    return [...m.values()].sort((x, y) => y.score - x.score);
  }, [flags.data]);
  return (
    <>
      <section className="pulse-hero">
        <h1>{p.intro || `How ${p.name} spends, legislates, judges and delivers, in the open.`}</h1>
        <p className="lede">Every figure here comes from official records and is updated as agencies publish. Anything flagged in red is a signal for review, not a finding of wrongdoing.</p>
        {pulse.data && <PulseLine points={pulse.data} />}
      </section>
      <div className="ledger-figs">
        {p.budget && <div><b>{pct(p.budget.utilisation, 0)}</b><span>of released funds spent in {p.budget.year}</span></div>}
        {p.budget && <div><b>{money(p.budget.released)}</b><span>released of {money(p.budget.appropriated)} budgeted</span></div>}
        {p.flags != null && <div><b style={{ color: "var(--alert)" }}>{num(p.flags)}</b><span>spending signals published</span></div>}
        {p.grievances && <div><b>{pct(p.grievances.closure_30d, 0)}</b><span>of complaints fixed within 30 days</span></div>}
        {p.judicial && <div><b>{num(p.judicial.pending)}</b><span>court cases pending</span></div>}
        {p.bills_open_for_comment != null && <div><b>{p.bills_open_for_comment}</b><span>bills open for your comment</span></div>}
      </div>
      {grouped.length > 0 && <section className="psec">
        <h2>Spending signals</h2>
        <p className="intro">Contracts and budgets our checks flagged. Status shows whether the responsible office has reviewed them.</p>
        <table className="t"><tbody>{grouped.slice(0, 8).map((a) => (
          <tr key={a.id}><td style={{ width: 54 }}><b style={{ color: "var(--alert)", fontSize: 18 }}>{Math.round(a.score)}</b></td><td><b>{a.title}</b>{a.count > 1 && <span className="small muted"> ({a.count} contracts)</span>}<div className="small muted">{a.agency} · {a.reasons[0]}{a.at_risk ? ` · ${money(a.at_risk)} at risk` : ""}</div></td>
            <td><Status s={a.status === "open" ? "unreviewed" : a.status} /></td></tr>))}</tbody></table>
        <p style={{ marginTop: 12 }}><Link to={`/p/${p.slug}/spending`}>All spending and contracts</Link></p>
      </section>}
      <section className="psec" style={{ borderTop: "1px solid var(--line-2)" }}>
        <h2>Have your say</h2>
        <div className="cols" style={{ marginTop: 16 }}>
          {p.has("grievances") && <div><h3>Report a problem with a public service</h3><p className="muted">Get a tracking code. Works on any phone by SMS{p.ussd ? " or USSD" : ""} too.</p><Link className="btn primary" to={`/p/${p.slug}/complaints`}>File or track a complaint</Link></div>}
          {p.has("whistleblower") && <div><h3>Report corruption safely</h3><p className="muted">Encrypted on your device before it is sent. We never learn who you are.</p><Link className="btn" to={`/p/${p.slug}/report`}>Report wrongdoing</Link></div>}
          {p.has("legislative") && <div><h3>Comment on a bill</h3><p className="muted">Tell lawmakers what you think before they vote.</p><Link className="btn ghost" to={`/p/${p.slug}/laws`}>See bills</Link></div>}
        </div>
      </section>
    </>
  );
}

function PulseLine({ points }: { points: any[] }) {
  const W = 1150, H = 150;
  const max = Math.max(4, ...points.map((p) => p.contracts));
  const x = (i: number) => (i / (points.length - 1)) * W;
  const y = (v: number) => H - 18 - (v / max) * (H - 36);
  return (
    <svg className="pulse-line" viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }} role="img" aria-label={`Contracts awarded per day over ${points.length} days, flagged days in red`}>
      <path d={points.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p.contracts)}`).join("")} fill="none" stroke="var(--ink)" strokeWidth="1.8" />
      {points.map((p, i) => p.flags > 0 ? <circle key={i} className="flagdot" cx={x(i)} cy={y(p.contracts)} r={3 + Math.min(4, p.flags)}><title>{p.date}: {p.flags} flagged of {p.contracts}</title></circle> : null)}
      <text x="0" y={H - 2} style={{ font: "500 12px var(--font)", fill: "var(--muted)" }}>{date(points[0].date)}</text>
      <text x={W} y={H - 2} textAnchor="end" style={{ font: "500 12px var(--font)", fill: "var(--muted)" }}>today · contracts per day, red = flagged</text>
    </svg>
  );
}

// ------------------------------------------------------------------ spending
export function PortalSpending() {
  const p = usePortal();
  const [year, setYear] = useState<number | null>(null);
  const b = useApi<any>(pub(p.slug, `/budget${year ? `?year=${year}` : ""}`), [year]);
  const [q, setQ] = useState("");
  const [flagged, setFlagged] = useState(false);
  const c = useApi<any[]>(pub(p.slug, `/contracts?q=${encodeURIComponent(q)}&flagged=${flagged}`), [q, flagged]);
  const [flagRec, setFlagRec] = useState<any>(null);
  return (
    <section className="psec">
      <h2>Budget and spending</h2>
      {b.data?.years?.length > 0 && <>
        <div className="row" style={{ margin: "10px 0 16px" }}><select style={{ width: 110 }} value={b.data.year} onChange={(e) => setYear(+e.target.value)} aria-label="Year">{b.data.years.map((y: number) => <option key={y}>{y}</option>)}</select>
          <span className="muted">Budgeted {money(b.data.totals.appropriated)} · released {money(b.data.totals.released)} · spent {money(b.data.totals.actual)}</span></div>
        <table className="t"><thead><tr><th>Agency</th><th className="n">Budgeted</th><th className="n">Released</th><th className="n">Spent</th><th style={{ width: 230 }}>Share of release spent</th></tr></thead>
          <tbody>{b.data.by_agency.map((a: any) => <tr key={a.agency_id}><td>{a.agency}</td><td className="n">{money(a.appropriated)}</td><td className="n">{money(a.released)}</td><td className="n">{money(a.actual)}</td>
            <td><Meter label="" value={a.utilisation || 0} max={1.2} fmt={(v) => pct(v, 0)} /></td></tr>)}</tbody></table></>}
      <h2 style={{ marginTop: 40 }}>Contracts</h2>
      <div className="row" style={{ margin: "10px 0 14px" }}><input placeholder="Search contracts" style={{ maxWidth: 320 }} value={q} onChange={(e) => setQ(e.target.value)} />
        <label className="check"><input type="checkbox" checked={flagged} onChange={(e) => setFlagged(e.target.checked)} />Only flagged</label></div>
      {!c.data ? <Loading /> : <div className="scroll"><table className="t"><thead><tr><th>Contract</th><th>Agency</th><th>Company</th><th className="n">Bids</th><th className="n">Value</th><th /></tr></thead>
        <tbody>{c.data.map((x) => <tr key={x.id}><td style={{ maxWidth: 320 }}>{x.anomaly_score >= 60 && <Tag tone="red">flagged</Tag>} {x.title}<div className="small muted">{x.ref} · {date(x.awarded_at)}</div></td>
          <td className="small">{x.agency}</td><td className="small">{x.vendor}</td><td className="n">{x.bidders}</td><td className="n">{money(x.value)}</td>
          <td><button className="linkbtn small" onClick={() => setFlagRec(x)}>Something wrong?</button></td></tr>)}</tbody></table></div>}
      {flagRec && <FlagModal dataset="contracts" record={flagRec.ref} onClose={() => setFlagRec(null)} />}
    </section>
  );
}

function FlagModal({ dataset, record, onClose }: { dataset: string; record: string; onClose: () => void }) {
  const p = usePortal();
  const [reason, setReason] = useState("");
  const [done, setDone] = useState(false);
  const [err, setErr] = useState("");
  return (
    <Modal title="Flag this record" onClose={onClose} footer={!done && <button className="btn primary" onClick={async () => {
      try { await api.post(pub(p.slug, "/data/flags"), { dataset, record_id: record, reason }); setDone(true); } catch (e: any) { setErr(e.message); } }}>Send</button>}>
      {done ? <div className="note good">Thank you. A reviewer will check record {record}. Flags that are upheld lower the dataset's reliability score until it's corrected.</div> : <>
        <p className="muted">Record {record}. Tell us what looks wrong. Don't include personal details.</p>
        <Field label="What's wrong?"><textarea value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        {err && <p className="err">{err}</p>}</>}
    </Modal>
  );
}

// ------------------------------------------------------------------ laws
export function PortalLaws() {
  const p = usePortal();
  const { data } = useApi<any[]>(pub(p.slug, "/bills"));
  const members = useApi<any[]>(pub(p.slug, "/members"));
  const [open, setOpen] = useState<string | null>(null);
  return (
    <section className="psec">
      <h2>Bills</h2>
      <p className="intro">Where every bill is in the process, how members voted, and bills you can comment on now.</p>
      {!data ? <Loading /> : <table className="t"><tbody>{data.map((b) => (
        <tr key={b.id} className="click" onClick={() => setOpen(b.id)}><td><b>{b.title}</b><div className="small muted">{b.number} · {b.sponsor} ({b.sponsor_party})</div></td>
          <td style={{ width: 220 }}><div className="stage-track">{Array.from({ length: 8 }, (_, i) => <i key={i} className={i < Math.round(b.progress / 12.5) ? "on" : ""} />)}</div><div className="small muted">{b.stage.replace(/_/g, " ")}</div></td>
          <td>{b.comments_open ? <Tag tone="plum">open for comment</Tag> : <Status s={b.status} />}</td></tr>))}</tbody></table>}
      <h2 style={{ marginTop: 40 }}>Members' attendance</h2>
      {members.data && <table className="t"><thead><tr><th>Member</th><th>Party</th><th>Constituency</th><th style={{ width: 240 }}>Sittings attended</th><th className="n">Votes missed</th></tr></thead>
        <tbody>{members.data.map((m) => <tr key={m.id}><td>{m.name}</td><td>{m.party}</td><td className="small">{m.constituency}</td><td><Meter label="" value={m.attendance || 0} fmt={(v) => pct(v, 0)} /></td><td className="n">{m.votes_missed}</td></tr>)}</tbody></table>}
      {open && <PortalBill id={open} onClose={() => setOpen(null)} />}
    </section>
  );
}

function PortalBill({ id, onClose }: { id: string; onClose: () => void }) {
  const p = usePortal();
  const { data } = useApi<any>(pub(p.slug, `/bills/${id}`));
  const [c, setC] = useState({ text: "", stance: "", region: "" });
  const [msg, setMsg] = useState("");
  if (!data) return <Modal title="Bill" onClose={onClose}><Loading /></Modal>;
  return (
    <Modal wide title={data.title} onClose={onClose}>
      <p>{data.summary}</p>
      <p className="small muted">{data.number} · {data.stage.replace(/_/g, " ")} · sponsored by {data.sponsor}</p>
      {data.votes.map((v: any) => <div key={v.held_at} style={{ margin: "14px 0" }}><b>{v.stage.replace(/_/g, " ")} vote: {v.result}</b>
        <div className="vote-bar" style={{ margin: "6px 0" }}>{["yes", "no", "abstain", "absent"].map((k) => <span key={k} style={{ width: `${(v.tally[k] || 0) / v.members.length * 100}%`, background: { yes: "var(--good)", no: "var(--alert)", abstain: "var(--accent)", absent: "var(--line)" }[k] }} />)}</div>
        <div className="small">{Object.entries(v.tally).map(([k, n]) => `${n} ${k}`).join(" · ")}</div>
        <details style={{ marginTop: 6 }}><summary className="small">How each member voted</summary><table className="t"><tbody>{v.members.map((m: any) => <tr key={m.name}><td>{m.name}</td><td>{m.party}</td><td>{m.choice}</td></tr>)}</tbody></table></details></div>)}
      <h3 style={{ margin: "18px 0 6px" }}>What citizens said</h3>
      <p className="small muted">{Object.entries(data.stance).map(([k, n]) => `${n} ${k}`).join(" · ") || "No published comments yet"}</p>
      {data.comments.slice(0, 6).map((x: any) => <blockquote key={x.id} style={{ margin: "8px 0", padding: "6px 12px", borderLeft: "3px solid var(--line)" }}>{x.text}<div className="small muted">{x.region} · {x.stance}</div></blockquote>)}
      {data.comments_open && <div className="secure" style={{ marginTop: 16 }}>
        <h3>Add your comment</h3>
        {msg ? <div className="note good">{msg}</div> : <>
          <Field label="Your comment" hint="Personal details like phone numbers and names are removed automatically."><textarea value={c.text} onChange={(e) => setC({ ...c, text: e.target.value })} /></Field>
          <div className="grid2"><Field label="Your view"><select value={c.stance} onChange={(e) => setC({ ...c, stance: e.target.value })}><option value="">Prefer not to say</option><option value="support">Support</option><option value="oppose">Oppose</option><option value="neutral">Neutral</option></select></Field>
            <Field label="Where you live (optional)"><select value={c.region} onChange={(e) => setC({ ...c, region: e.target.value })}><option value="">Prefer not to say</option>{p.jurisdictions.map((j: any) => <option key={j.id}>{j.name}</option>)}</select></Field></div>
          <button className="btn primary" onClick={async () => { try { const r = await api.post(pub(p.slug, `/bills/${id}/comments`), c); setMsg(r.status === "published" ? "Your comment is published." : "Thank you. Your comment will appear once it's been checked."); } catch (e: any) { setMsg(e.message); } }}>Send comment</button></>}
      </div>}
    </Modal>
  );
}

// ------------------------------------------------------------------ courts
export function PortalCourts() {
  const p = usePortal();
  const { data } = useApi<any>(pub(p.slug, "/courts"));
  const [q, setQ] = useState("");
  const r = useApi<any[]>(pub(p.slug, `/rulings?q=${encodeURIComponent(q)}`), [q]);
  if (!data) return <Loading />;
  return (
    <section className="psec">
      <h2>Courts</h2>
      <p className="intro">How long cases take and how many are waiting, by type of court. Party names in rulings are reduced to initials.</p>
      <div className="ledger-figs" style={{ marginBottom: 24 }}><div><b>{num(data.pending)}</b><span>cases pending</span></div><div><b>{data.avg_months_to_resolve ?? "–"} months</b><span>average to resolve</span></div><div><b>{pct(data.disposal_rate, 0)}</b><span>disposal rate</span></div></div>
      <div className="cols">
        <table className="t"><thead><tr><th>Court type</th><th className="n">Pending</th><th className="n">Avg months</th><th className="n">Backlog (years)</th></tr></thead>
          <tbody>{data.by_court_type.map((c: any) => <tr key={c.court_type}><td>{c.court_type}</td><td className="n">{num(c.pending)}</td><td className="n">{c.avg_months_to_resolve ?? "–"}</td><td className="n">{c.backlog_years ?? "–"}</td></tr>)}</tbody></table>
        <LineChart height={220} series={[{ name: "Average months to resolve", color: "var(--primary)", points: data.trend.map((t: any) => ({ x: t.quarter, y: t.avg_months })) }]} yFmt={(v) => v.toFixed(0)} />
      </div>
      <h2 style={{ marginTop: 40 }}>Rulings</h2>
      <input placeholder="Search by topic or words" style={{ maxWidth: 340, margin: "8px 0 14px" }} value={q} onChange={(e) => setQ(e.target.value)} />
      {(r.data || []).map((x) => <div key={x.id} style={{ padding: "12px 0", borderBottom: "1px solid var(--line-2)" }}><b>{x.title}</b><div className="small muted">{x.court} · {x.judge} · {x.topic} · {date(x.delivered_at)}</div><p style={{ margin: "6px 0 0" }}>{x.excerpt}</p></div>)}
    </section>
  );
}

// ------------------------------------------------------------------ sectors
export function PortalSector() {
  const p = usePortal();
  const { name = "" } = useParams();
  const { data } = useApi<any>(pub(p.slug, `/sector/${name}`), [name]);
  if (!data) return <Loading />;
  if (name === "health") return (
    <section className="psec"><h2>Health</h2><p className="intro">What public hospitals pay for medicines compared with reference prices, and how quickly outbreaks get a response.</p>
      <table className="t"><thead><tr><th>Medicine</th><th className="n">Typical price paid</th><th className="n">Reference price</th><th className="n">Difference</th></tr></thead>
        <tbody>{data.drug_prices.map((d: any) => <tr key={d.item}><td>{d.item}</td><td className="n">{money(d.median_paid)}</td><td className="n">{money(d.reference)}</td>
          <td className="n" style={{ color: (d.premium_pct || 0) > 25 ? "var(--alert)" : "inherit" }}>{d.premium_pct != null ? `${d.premium_pct > 0 ? "+" : ""}${d.premium_pct}%` : "–"}</td></tr>)}</tbody></table>
      <div className="ledger-figs" style={{ marginTop: 24 }}><div><b>{pct(data.avg_occupancy, 0)}</b><span>average hospital bed occupancy</span></div><div><b>{data.median_response_hours ?? "–"} hours</b><span>median outbreak alert to response</span></div></div>
    </section>);
  if (name === "education") return (
    <section className="psec"><h2>Education</h2><p className="intro">Funding, class sizes and exam results in each region, for {data.period}.</p>
      <table className="t"><thead><tr><th>Region</th><th className="n">Funding per student</th><th className="n">Pupils per teacher</th><th className="n">Teacher attendance</th><th className="n">Exam pass rate</th></tr></thead>
        <tbody>{data.regions.map((r: any) => <tr key={r.region}><td>{r.region}</td><td className="n">{money(r.funding_per_student)}</td><td className="n">{r.pupil_teacher_ratio}</td><td className="n">{r.suppressed ? "–" : pct(r.teacher_attendance, 0)}</td><td className="n">{pct(r.pass_rate, 0)}</td></tr>)}</tbody></table>
      <p className="small muted" style={{ marginTop: 10 }}>Teacher attendance is shown only for groups of {data.min_group_size} or more schools, so no individual can be identified.</p>
    </section>);
  return (
    <section className="psec"><h2>{name === "defense" ? "Defence oversight" : "Public projects"}</h2>
      <p className="intro">{name === "defense" ? "Non-classified defence projects, contracts and committee oversight reports." : "Every capital project, whether it is on time and on budget, and how contractors perform."}</p>
      <table className="t"><thead><tr><th>Project</th><th>Contractor</th><th className="n">Budget</th><th className="n">Over budget</th><th>Progress</th><th>Status</th></tr></thead>
        <tbody>{data.projects.map((x: any) => <tr key={x.id}><td>{x.flag && <Tag tone="red">behind or over</Tag>} {x.name}<div className="small muted">{x.region}</div></td><td className="small">{x.contractor}</td><td className="n">{money(x.budget)}</td>
          <td className="n">{x.cost_overrun_pct > 0 ? `+${x.cost_overrun_pct}%` : "–"}</td><td style={{ width: 160 }}><div className="bar"><i style={{ width: `${x.progress_pct}%` }} /></div><span className="small muted">{x.progress_pct}%</span></td><td><Status s={x.status} /></td></tr>)}</tbody></table>
      {data.reports?.length > 0 && <><h2 style={{ marginTop: 40 }}>Oversight reports</h2>{data.reports.map((r: any) => <details key={r.id} style={{ padding: "10px 0", borderBottom: "1px solid var(--line-2)" }}><summary><b>{r.title}</b> <span className="small muted">{date(r.published_at)}</span></summary><p style={{ whiteSpace: "pre-wrap" }}>{r.body}</p></details>)}</>}
    </section>);
}

// ------------------------------------------------------------------ complaints
export function PortalComplaints() {
  const p = usePortal();
  const board = useApi<any>(pub(p.slug, "/grievances"));
  const [f, setF] = useState({ agency_id: "", jurisdiction_id: "", category: "", description: "", contact: "" });
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState("");
  const [t, setT] = useState({ code: "", pin: "" });
  const [tr, setTr] = useState<any>(null);
  const execAgencies = p.agencies.filter((a: any) => a.arm === "executive");
  return (
    <section className="psec">
      <div className="cols">
        <div>
          <h2>Report a problem</h2>
          <p className="intro">Your complaint goes to the responsible office with a deadline to respond. Progress is public; your details are not.</p>
          {res ? <div className="secure"><p>Your complaint has been logged. Keep these to check progress:</p>
            <div className="refcode">{res.code}</div><p className="small">PIN <b className="refcode" style={{ fontSize: 18 }}>{res.pin}</b> · response due by {date(res.due_at)} · sent to {res.agency}</p>
            {res.redactions > 0 && <p className="small muted">We removed {res.redactions} personal detail{res.redactions > 1 ? "s" : ""} from your text before saving it.</p>}</div> :
            <form onSubmit={async (e) => { e.preventDefault(); setErr(""); try { setRes(await api.post(pub(p.slug, "/grievances"), { ...f, agency_id: f.agency_id || null, jurisdiction_id: f.jurisdiction_id || null })); } catch (er: any) { setErr(er.message); } }}>
              <div className="grid2">
                <Field label="Which office?"><select required value={f.agency_id} onChange={(e) => setF({ ...f, agency_id: e.target.value })}><option value="">Choose</option>{execAgencies.map((a: any) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
                <Field label="What kind of problem?"><select required value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}><option value="">Choose</option>{(board.data?.categories || []).map((c: string) => <option key={c}>{c}</option>)}</select></Field>
              </div>
              <Field label="Where?"><select value={f.jurisdiction_id} onChange={(e) => setF({ ...f, jurisdiction_id: e.target.value })}><option value="">Choose</option>{p.jurisdictions.map((j: any) => <option key={j.id} value={j.id}>{j.name}</option>)}</select></Field>
              <Field label="What happened?"><textarea required value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
              <Field label="Phone for updates (optional)" hint="Only the office can see it. It's never published."><input value={f.contact} onChange={(e) => setF({ ...f, contact: e.target.value })} placeholder="+234…" /></Field>
              {err && <p className="err">{err}</p>}
              <button className="btn primary">Send complaint</button>
            </form>}
          {p.ussd && <p className="small muted" style={{ marginTop: 14 }}>No internet? Dial the USSD code shown on posters at government offices, or text COMPLAIN followed by the office code and your message.</p>}
        </div>
        <div>
          <h2>Track a complaint</h2>
          <form className="row" style={{ margin: "14px 0" }} onSubmit={async (e) => { e.preventDefault(); try { setTr(await api.post(pub(p.slug, "/grievances/track"), t)); } catch (er: any) { setTr({ error: er.message }); } }}>
            <input required style={{ maxWidth: 150 }} placeholder="G-XXXXXX" value={t.code} onChange={(e) => setT({ ...t, code: e.target.value })} />
            <input style={{ maxWidth: 110 }} placeholder="PIN (optional)" value={t.pin} onChange={(e) => setT({ ...t, pin: e.target.value })} />
            <button className="btn">Track</button>
          </form>
          {tr && (tr.error ? <p className="err">{tr.error}</p> : <div className="secure">
            <div className="row"><b>{tr.code}</b><Status s={tr.status} />{tr.overdue && <Tag tone="red">past deadline</Tag>}</div>
            <p className="small muted">{tr.agency} · filed {tr.filed} · due {tr.due}</p>
            {tr.description && <p>{tr.description}</p>}
            <table className="t"><tbody>{tr.history.map((h: any, i: number) => <tr key={i}><td className="small">{h.at}</td><td>{h.status.replace("_", " ")}</td><td className="small">{h.note}</td></tr>)}</tbody></table></div>)}
          {board.data && <><h3 style={{ marginTop: 30 }}>How offices are responding</h3>
            <table className="t"><thead><tr><th>Office</th><th className="n">Received</th><th className="n">Fixed in 30 days</th><th className="n">Avg days</th></tr></thead>
              <tbody>{board.data.by_agency.map((a: any) => <tr key={a.agency}><td className="small">{a.agency}</td><td className="n">{a.received}</td><td className="n">{pct(a.within_30_days, 0)}</td><td className="n">{a.avg_days_to_fix ?? "–"}</td></tr>)}</tbody></table></>}
        </div>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ whistleblower
export function PortalReport() {
  const p = usePortal();
  const [key, setKey] = useState<any>(null);
  const [kerr, setKerr] = useState("");
  const [f, setF] = useState({ category: "bribery", agency: "", when: "", details: "", contact: "" });
  const [files, setFiles] = useState<File[]>([]);
  const [done, setDone] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [st, setSt] = useState({ ref: "", pin: "" });
  const [status, setStatus] = useState<any>(null);
  useEffect(() => { api.get(pub(p.slug, "/whistle/key")).then(setKey).catch((e) => setKerr(e.message)); }, [p.slug]);
  async function send(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    if (f.details.trim().length < 20) return setErr("Please describe what happened in a little more detail.");
    if (files.reduce((a, x) => a + x.size, 0) > 8 * 1024 * 1024) return setErr("Attachments can be up to 8 MB in total.");
    setBusy(true);
    try {
      const evidence = await Promise.all(files.map(fileToBase64));
      const envelope = await encryptReport(key.public_key, { ...f, evidence });
      setDone(await api.post(pub(p.slug, "/whistle/reports"), { key_id: key.id, envelope, category: f.category }));
    } catch (er: any) { setErr(er.message); } finally { setBusy(false); }
  }
  return (
    <section className="psec" style={{ maxWidth: 820 }}>
      <h2>Report wrongdoing, safely</h2>
      <p className="intro">Your report is encrypted on this device before it is sent. Only the investigation team holds the key. We don't record your IP address or the exact time, and you don't need to give your name.</p>
      <div className="note" style={{ marginBottom: 18 }}>For extra safety, use a device and network that aren't monitored by your employer, and remove names from photos and file properties before attaching them.</div>
      {kerr ? <div className="note warn">{kerr}</div> : !key ? <Loading /> : done ? (
        <div className="secure">
          <p>Your report was received. Write these down. They are the only way to check progress, and we can't recover them:</p>
          <div className="refcode">{done.ref}</div>
          <p>PIN <span className="refcode" style={{ fontSize: 22 }}>{done.pin}</span></p>
          <p className="small muted">Encrypted with key {key.fingerprint.slice(0, 16)}…</p>
        </div>) : (
        <form className="secure" onSubmit={send}>
          <div className="grid2">
            <Field label="What kind of wrongdoing?"><select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
              {[["bribery", "Bribery or extortion"], ["procurement", "Procurement fraud"], ["ghost_workers", "Ghost workers or payroll fraud"], ["diversion", "Diversion of funds"], ["abuse_of_office", "Abuse of office"], ["other", "Something else"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
            <Field label="Which office or project?"><input value={f.agency} onChange={(e) => setF({ ...f, agency: e.target.value })} /></Field>
          </div>
          <Field label="When did it happen?"><input value={f.when} onChange={(e) => setF({ ...f, when: e.target.value })} placeholder="e.g. March 2026, ongoing" /></Field>
          <Field label="What happened?" hint="Who, what, where, how much. Encrypted before it leaves this page."><textarea style={{ minHeight: 160 }} value={f.details} onChange={(e) => setF({ ...f, details: e.target.value })} /></Field>
          <Field label="Evidence (optional)" hint="Documents or photos, up to 8 MB in total. Also encrypted."><input type="file" multiple onChange={(e) => setFiles(Array.from(e.target.files || []))} /></Field>
          <Field label="A way to reach you (optional)" hint="Only if you want investigators to contact you. An anonymous email works."><input value={f.contact} onChange={(e) => setF({ ...f, contact: e.target.value })} /></Field>
          {err && <p className="err">{err}</p>}
          <button className="btn primary" disabled={busy}>{busy ? "Encrypting and sending…" : "Encrypt and send"}</button>
        </form>)}
      <h3 style={{ marginTop: 36 }}>Check a report you made</h3>
      <form className="row" style={{ margin: "10px 0" }} onSubmit={async (e) => { e.preventDefault(); try { setStatus(await api.post(pub(p.slug, "/whistle/status"), st)); } catch (er: any) { setStatus({ error: er.message }); } }}>
        <input required style={{ maxWidth: 190 }} placeholder="W-XXXXXXXX" value={st.ref} onChange={(e) => setSt({ ...st, ref: e.target.value })} />
        <input required style={{ maxWidth: 120 }} placeholder="PIN" value={st.pin} onChange={(e) => setSt({ ...st, pin: e.target.value })} />
        <button className="btn">Check</button>
      </form>
      {status && (status.error ? <p className="err">{status.error}</p> : <table className="t"><tbody>{status.updates.map((u: any, i: number) => <tr key={i}><td className="small">{u.at}</td><td><Status s={u.status} /></td><td>{u.message}</td></tr>)}</tbody></table>)}
    </section>
  );
}

// ------------------------------------------------------------------ rate services
export function PortalRate() {
  const p = usePortal();
  const { data } = useApi<any>(pub(p.slug, "/survey"));
  const [ans, setAns] = useState<Record<string, number>>({});
  const [jur, setJur] = useState("");
  const [msg, setMsg] = useState("");
  if (!data) return <Loading />;
  const sv = data.active;
  return (
    <section className="psec">
      <div className="cols">
        <div>
          <h2>Rate public services</h2>
          {!sv ? <p className="muted">No survey is running right now.</p> : msg ? <div className="note good">{msg}</div> : <>
            <p className="intro">{sv.title}. 1 is very poor, 5 is very good. Anonymous.</p>
            {sv.questions.map((q: any) => (
              <div key={q.id} style={{ marginBottom: 14 }}><b>{q.text}</b>
                <div className="seg" style={{ marginTop: 6 }}>{[1, 2, 3, 4, 5].map((n) => <button key={n} type="button" aria-pressed={ans[q.id] === n} onClick={() => setAns({ ...ans, [q.id]: n })}>{n}</button>)}</div></div>))}
            <Field label="Where you live"><select value={jur} onChange={(e) => setJur(e.target.value)}><option value="">Prefer not to say</option>{p.jurisdictions.map((j: any) => <option key={j.id} value={j.id}>{j.name}</option>)}</select></Field>
            <button className="btn primary" onClick={async () => { try { await api.post(pub(p.slug, "/survey"), { survey_id: sv.id, answers: ans, jurisdiction_id: jur || null }); setMsg("Thank you. Results update as responses come in."); } catch (e: any) { setMsg(e.message); } }}>Send ratings</button></>}
        </div>
        <div>
          <h2>Results</h2>
          {data.results.filter((r: any) => r.overall).map((r: any) => (
            <div key={r.id} style={{ marginBottom: 24 }}><p className="muted">{r.title} · {num(r.responses)} responses</p>
              <BarList items={r.questions.map((q: any) => ({ label: q.text.replace(/^How (satisfied are you with|reliable is|would you rate) /i, "").replace(/\?$/, ""), value: r.overall[q.id] || 0 }))} fmt={(v) => `${v.toFixed(1)} / 5`} color="var(--primary)" /></div>))}
        </div>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ open data
export function PortalData() {
  const p = usePortal();
  const { data } = useApi<any>(pub(p.slug, "/data"));
  if (!data) return <Loading />;
  return (
    <section className="psec">
      <h2>Open data</h2>
      <p className="intro">Download what we publish. Each version is fingerprinted and chained to the one before, so anyone can check nothing was quietly changed.</p>
      <p className={data.chain.valid ? "ok" : "err"}>{data.chain.valid ? `Publication record intact: ${data.chain.versions} publications, latest fingerprint ${(data.chain.head || "").slice(0, 16)}…` : "Publication record check failed."}</p>
      <table className="t"><thead><tr><th>Dataset</th><th className="n">Rows</th><th>Updated</th><th className="n">Freshness</th><th className="n">Reliability</th><th>Download</th></tr></thead>
        <tbody>{data.datasets.map((d: any) => <tr key={d.slug}><td><b>{d.title}</b><div className="small muted">version {d.version} · fingerprint <code>{(d.content_hash || "").slice(0, 12)}</code></div></td><td className="n">{num(d.rows)}</td><td>{date(d.published_at)}</td>
          <td className="n">{pct(d.freshness, 0)}</td><td className="n">{d.reliability != null ? pct(d.reliability, 0) : "–"}</td>
          <td>{!d.version ? <span className="small muted">not yet published</span> : data.api ? <span className="row"><a href={`/api/v1/${p.slug}/datasets/${d.slug}?format=csv`}>CSV</a><a href={`/api/v1/${p.slug}/datasets/${d.slug}`}>JSON</a></span> : <span className="small muted">API on National plans</span>}</td></tr>)}</tbody></table>
      {data.missing.length > 0 && <><h2 style={{ marginTop: 40 }}>Missing data</h2><p className="intro">Offices that are required to publish these datasets but haven't, or are late.</p>
        <table className="t"><tbody>{data.missing.map((m: any, i: number) => <tr key={i}><td>{m.agency}</td><td>{m.title}</td><td>{m.never_published ? <Tag tone="red">never published</Tag> : <Tag tone="yellow">{m.days_since} days since last update</Tag>}</td></tr>)}</tbody></table></>}
      {data.api && <p className="small muted" style={{ marginTop: 20 }}>Developers: <code>{location.origin}/api/v1/{p.slug}/datasets</code> · licence CC BY 4.0</p>}
    </section>
  );
}

export function PortalGovernance() {
  const p = usePortal();
  const { data } = useApi<any>(pub(p.slug, "/governance"));
  if (!data) return <Loading />;
  return (
    <section className="psec" style={{ maxWidth: 860 }}>
      <h2>Who oversees this portal</h2>
      <p className="intro">An independent board, with a non-voting government liaison, sets publishing rules and commissions an annual independent audit.</p>
      <table className="t"><tbody>{data.board.map((b: any) => <tr key={b.name}><td>{b.name}</td><td>{b.seat.replace(/_/g, " ")}</td><td>{b.voting ? "" : <span className="muted">non-voting</span>}</td></tr>)}</tbody></table>
      <h2 style={{ marginTop: 36 }}>Decisions and audits</h2>
      {data.documents.map((d: any) => <div key={d.id} style={{ padding: "12px 0", borderBottom: "1px solid var(--line-2)" }}><b>{d.title}</b><div className="small muted">{date(d.published_at)}</div><p style={{ margin: "6px 0 0" }}>{d.body}</p></div>)}
    </section>
  );
}
