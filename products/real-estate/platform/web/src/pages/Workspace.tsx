import React, { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { MODULE_NAV, PageHead } from "../components/Shell";
import { BarList, Copy, Empty, ErrorNote, Field, Figures, LineChart, Loading, Modal, Panel, Spark, Status, Tabs, Tag, useAction, useApi, useToast } from "../components/ui";
import { ago, api, date, fullMoney, money, num, pct, Plan } from "../lib/api";
import { can, useCatalogFor, useSession } from "../lib/session";

// ------------------------------------------------------------------ overview
export function Overview() {
  const { me, catalog } = useSession();
  const { data: ov, loading, error } = useApi<any>("/api/m/overview");
  const org = me!.org!;
  const done = org.settings?.onboarding_dismissed;
  if (loading) return <Loading />;
  const short = (id: string) => catalog?.modules.find((m) => m.id === id)?.short || id;
  const path = (id: string) => MODULE_NAV.find((m) => m.id === id)?.path;
  const figures: { v: React.ReactNode; l: string; flag?: boolean }[] = [];
  if (ov?.entity) figures.push({ v: num(ov.entity.golden_records), l: `golden properties from ${num(ov.entity.source_records)} records` });
  if (ov?.index?.latest) figures.push({ v: ov.index.latest.value.toFixed(1), l: `price index, ${ov.index.latest.period} (base 100)` });
  if (ov?.avm) figures.push({ v: num(ov.avm.valuations_30d), l: "valuations in the last 30 days" });
  if (ov?.rentrisk) figures.push({ v: `${ov.rentrisk.expected_loss_pct}%`, l: "of rent roll at risk this month", flag: ov.rentrisk.expected_loss_pct > 8 });
  if (ov?.registry) figures.push({ v: num(ov.registry.titles), l: `titles on the ledger, ${ov.registry.disputed} disputed`, flag: ov.registry.disputed > 0 });
  if (ov?.maintenance) figures.push({ v: num(ov.maintenance.open), l: "open maintenance tickets" });
  if (ov?.vacancy) figures.push({ v: `${ov.vacancy.vacant}/${ov.vacancy.units}`, l: "units vacant", flag: ov.vacancy.vacant > 0 });
  if (ov?.privacy) figures.push({ v: num(ov.privacy.open_requests), l: "open data-subject requests", flag: ov.privacy.open_requests > 0 });
  if (ov?.sync) figures.push({ v: num(ov.sync.devices), l: "field devices syncing" });
  const empty = ov?.entity?.source_records === 0 || (!ov?.entity && !ov?.index?.latest && !ov?.registry?.titles);
  return (
    <div className="stack">
      <PageHead title={`Good ${new Date().getHours() < 12 ? "morning" : new Date().getHours() < 17 ? "afternoon" : "evening"}, ${me!.user!.name.split(" ")[0] || ""}`}
        sub={`${org.name} · ${org.modules.length} solution${org.modules.length === 1 ? "" : "s"} on the ${org.plan} plan`} />
      <ErrorNote error={error} />
      {empty && !done && (
        <div className="note warn row between">
          <span>Your workspace has no data yet. Load realistic sample data or connect your own sources.</span>
          <Link className="btn sm" to="/app/get-started">Get started</Link>
        </div>
      )}
      {figures.length > 0 && <Figures items={figures.slice(0, 5)} />}
      <div className="cols wide-left">
        {ov?.index?.series?.length ? (
          <Panel title="Price index, all zones" actions={<Link to="/app/price-index" className="small">Open</Link>}>
            <LineChart series={[{ name: "Hedonic index", color: "var(--verdigris)", points: ov.index.series.map((p: any) => ({ x: p.period, y: p.value })) }]}
              band={ov.index.series.map((p: any) => ({ x: p.period, lo: p.ci_low, hi: p.ci_high }))} height={220} />
          </Panel>
        ) : ov?.rentrisk ? (
          <Panel title="Tenant risk bands" actions={<Link to="/app/rent-risk" className="small">Open</Link>}>
            <BarList items={["low", "medium", "high"].map((b) => ({ label: b, value: ov.rentrisk.bands[b] || 0 }))} />
          </Panel>
        ) : <Panel title="Solutions"><p className="muted">Open a solution from the menu to begin.</p></Panel>}
        <Panel title="Your solutions">
          <table className="t"><tbody>
            {org.modules.map((m) => <tr key={m}><td><Link to={`/app/${path(m)}`}>{short(m)}</Link></td><td className="n"><Status s="active" /></td></tr>)}
          </tbody></table>
          {can(me!.role, "owner") && org.plan !== "enterprise" && <p className="small" style={{ marginTop: 12 }}><Link to="/app/settings/billing">Add solutions</Link></p>}
        </Panel>
      </div>
      {ov?.usage && Object.keys(ov.usage).length > 0 && <Panel title="Usage this month">
        <div className="grid3">{Object.entries(ov.usage).map(([k, v]) => <div key={k} className="meter" style={{ gridTemplateColumns: "1fr 80px" }}><span>{k.replace(/_/g, " ")}</span><b className="num" style={{ textAlign: "right" }}>{num(v as number)}</b></div>)}</div>
      </Panel>}
    </div>
  );
}

// ------------------------------------------------------------------ onboarding checklist
export function GetStarted() {
  const { me, refresh } = useSession();
  const { busy, run } = useAction();
  const nav = useNavigate();
  const toast = useToast();
  const org = me!.org!;
  const { data: o, reload } = useApi<any>("/api/org");
  const steps = o?.onboarding || {};
  const [result, setResult] = useState<any>(null);
  async function sample() {
    const r = await run(() => api.post("/api/m/sample-data", { train: true }), "Sample data loaded and models trained");
    if (r) { setResult(r); reload(); }
  }
  async function mark(step: string) { await api.post("/api/org/onboarding", { step }); reload(); }
  const items = [
    { k: "profile", t: "Create your workspace", d: `${org.name} on the ${org.plan} plan.`, done: true },
    { k: "modules", t: "Choose your solutions", d: org.modules.join(", "), done: true, link: "/app/settings/billing" },
    { k: "data", t: "Load data", d: "Load realistic Nigerian sample data and train the models, or upload your own CSV, Excel or JSON files from each solution.", action: <button className="btn sm primary" disabled={busy} onClick={sample}>{busy ? "Loading and training…" : "Load sample data"}</button> },
    { k: "team", t: "Invite your team", d: "Give analysts, viewers and field agents their own sign-in.", link: "/app/settings/team" },
    { k: "api", t: "Connect your systems", d: "Create a scoped API key and call the REST API from your CRM, lending or listings platform.", link: "/app/settings/api-keys" },
  ];
  if (!o) return <Loading />;
  return (
    <div style={{ maxWidth: 820 }} className="stack">
      <PageHead title="Get started" sub="Five steps to a working platform. Most teams finish in ten minutes." />
      <Panel flush>
        <ul className="checklist" style={{ padding: "0 18px" }}>
          {items.map((i) => {
            const isDone = i.done || steps[i.k];
            return (
              <li key={i.k}>
                <span className={`tick ${isDone ? "on" : ""}`}>{isDone ? "✓" : ""}</span>
                <div className="grow"><b>{i.t}</b><div className="small muted">{i.d}</div></div>
                {i.action}
                {i.link && <Link className="btn sm ghost" to={i.link} onClick={() => mark(i.k)}>Open</Link>}
              </li>
            );
          })}
        </ul>
      </Panel>
      {result && <Panel title="What was loaded">
        <pre className="code">{JSON.stringify(result, null, 2)}</pre>
      </Panel>}
      <div className="row">
        <button className="btn" onClick={async () => { await api.post("/api/org/onboarding", { step: "complete" }); await api.patch("/api/org", { settings: { onboarding_dismissed: true } }).catch(() => {}); await refresh(); nav("/app"); }}>
          I'm done, go to overview
        </button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ team
export function Team() {
  const { me, catalog } = useSession();
  const { data, reload, loading } = useApi<any>("/api/org/members");
  const { busy, run } = useAction();
  const [f, setF] = useState({ email: "", role: "analyst" });
  const [link, setLink] = useState("");
  const admin = can(me!.role, "admin");
  if (loading || !data) return <Loading />;
  return (
    <div className="stack">
      <PageHead title="Team" sub="Everyone with access to this organisation, and what they can do." />
      {admin && <Panel title="Invite someone">
        <form className="row" onSubmit={async (e) => {
          e.preventDefault();
          const r = await run(() => api.post("/api/org/invites", f), `Invitation sent to ${f.email}`);
          if (r) { setF({ ...f, email: "" }); setLink(r.link || ""); reload(); }
        }}>
          <input style={{ maxWidth: 320 }} type="email" required placeholder="name@company.com" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} aria-label="Email" />
          <select style={{ maxWidth: 180 }} value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })} aria-label="Role">
            {Object.keys(data.roles).filter((r) => r !== "owner" || me!.role === "owner").map((r) => <option key={r} value={r}>{r.replace("_", " ")}</option>)}
          </select>
          <button className="btn primary" disabled={busy}>Send invitation</button>
        </form>
        {link && <div className="note" style={{ marginTop: 12 }}>Email isn't configured on this server, so share this link: <code>{link}</code> <Copy text={link} /></div>}
        <dl className="kv small" style={{ marginTop: 14 }}>{Object.entries(data.roles).map(([r, d]) => <React.Fragment key={r}><dt>{r.replace("_", " ")}</dt><dd>{d as string}</dd></React.Fragment>)}</dl>
      </Panel>}
      <Panel title={`Members (${data.members.length})`} flush>
        <table className="t">
          <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Two-factor</th><th>Last sign-in</th><th /></tr></thead>
          <tbody>{data.members.map((m: any) => (
            <tr key={m.id}>
              <td>{m.name}</td><td>{m.email}</td>
              <td>{admin && m.email !== me!.user!.email ? (
                <select value={m.role} style={{ height: 30, width: 140 }} onChange={(e) => run(() => api.patch(`/api/org/members/${m.id}`, { role: e.target.value }), "Role updated").then(reload)}>
                  {Object.keys(data.roles).map((r) => <option key={r} value={r}>{r.replace("_", " ")}</option>)}
                </select>) : <Tag>{m.role.replace("_", " ")}</Tag>}</td>
              <td>{m.mfa ? <Tag tone="green">on</Tag> : <span className="muted">off</span>}</td>
              <td className="muted">{ago(m.last_login_at)}</td>
              <td className="n">{admin && m.role !== "owner" && m.email !== me!.user!.email &&
                <button className="btn sm danger" onClick={() => confirm(`Remove ${m.email}?`) && run(() => api.del(`/api/org/members/${m.id}`), "Removed").then(reload)}>Remove</button>}</td>
            </tr>))}
          </tbody>
        </table>
      </Panel>
      {data.invites.length > 0 && <Panel title="Pending invitations" flush>
        <table className="t"><tbody>{data.invites.map((i: any) => (
          <tr key={i.id}><td>{i.email}</td><td><Tag>{i.role}</Tag></td><td className="muted">{i.expired ? "expired" : `expires ${ago(i.expires_at)}`}</td>
            <td className="n">{admin && <button className="btn sm ghost" onClick={() => run(() => api.del(`/api/org/invites/${i.id}`), "Invitation revoked").then(reload)}>Revoke</button>}</td></tr>
        ))}</tbody></table>
      </Panel>}
    </div>
  );
}

// ------------------------------------------------------------------ API keys
export function ApiKeys() {
  const { catalog } = useSession();
  const { data, reload } = useApi<any[]>("/api/org/api-keys");
  const { busy, run } = useAction();
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["*"]);
  const [created, setCreated] = useState<string>("");
  return (
    <div className="stack">
      <PageHead title="API keys" sub={<>Call every solution from your own systems. Send the key as <code>X-API-Key</code>. Full reference at <a href="/api/docs" target="_blank">/api/docs</a>.</>} />
      <Panel title="Create a key">
        <form onSubmit={async (e) => {
          e.preventDefault();
          const r = await run(() => api.post("/api/org/api-keys", { name, scopes }));
          if (r) { setCreated(r.key); setName(""); reload(); }
        }}>
          <div className="grid2">
            <Field label="Name" hint="Where it's used, e.g. 'Mortgage origination system'"><input required value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="Access">
              <select value={scopes.join(",")} onChange={(e) => setScopes(e.target.value.split(","))}>
                <option value="*">All solutions, read and write</option>
                <option value="read,*">All solutions, read only</option>
                {catalog?.modules.map((m) => <option key={m.id} value={`${m.id},write`}>{m.short} only</option>)}
              </select>
            </Field>
          </div>
          <button className="btn primary" disabled={busy}>Create key</button>
        </form>
        {created && <div className="note warn" style={{ marginTop: 14 }}>
          <b>Copy this key now. It won't be shown again.</b><div className="row" style={{ marginTop: 8 }}><code>{created}</code><Copy text={created} /></div>
          <pre className="code" style={{ marginTop: 10 }}>{`curl -X POST ${location.origin}/api/m/avm/value \\\n  -H "X-API-Key: ${created}" -H "content-type: application/json" \\\n  -d '{"zone":"Lekki Phase 1","property_type":"flat","size_m2":150,"bedrooms":3}'`}</pre>
        </div>}
      </Panel>
      <Panel title="Keys" flush>
        {!data?.length ? <Empty title="No keys yet" /> : <table className="t">
          <thead><tr><th>Name</th><th>Prefix</th><th>Scopes</th><th>Created</th><th>Last used</th><th /></tr></thead>
          <tbody>{data.map((k) => (
            <tr key={k.id}><td>{k.name}</td><td><code>{k.prefix}</code></td><td>{k.scopes.join(", ")}</td><td>{date(k.created_at)}</td><td className="muted">{ago(k.last_used_at)}</td>
              <td className="n">{k.revoked_at ? <Tag tone="red">revoked</Tag> : <button className="btn sm danger" onClick={() => confirm("Revoke this key? Systems using it will stop working.") && run(() => api.del(`/api/org/api-keys/${k.id}`), "Key revoked").then(reload)}>Revoke</button>}</td></tr>
          ))}</tbody>
        </table>}
      </Panel>
    </div>
  );
}

// ------------------------------------------------------------------ billing
export function Billing() {
  const { me, refresh } = useSession();
  const [qs] = useSearchParams();
  const { data, reload, loading, error } = useApi<any>("/api/org/billing");
  const { busy, run } = useAction();
  const [pick, setPick] = useState<{ plan: string; modules: string[]; interval: "month" | "year" } | null>(null);
  const owner = can(me!.role, "owner");
  useEffect(() => {
    const ref = qs.get("ref");
    if (ref && owner) run(() => api.post("/api/org/billing/confirm", { reference: ref })).then((r: any) => { if (r?.status === "active") { refresh(); reload(); } });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  if (loading) return <Loading />;
  if (error || !data) return <ErrorNote error={error} />;
  const cat = data.catalog;
  const cur = data.currency;
  const plan: Plan = cat.plans.find((p: Plan) => p.id === data.plan);
  return (
    <div className="stack">
      <PageHead title="Plan & billing" sub={`Billing in ${cur}. Payments by ${data.provider === "manual" ? "invoice and bank transfer" : data.provider === "paystack" ? "Paystack (cards, bank, USSD)" : "Stripe (cards)"}.`} />
      <Figures items={[
        { v: plan?.name, l: `current plan, ${data.status.replace("_", " ")}` },
        { v: data.modules.length, l: "solutions included" },
        { v: data.trial_ends_at ? date(data.trial_ends_at) : "–", l: "trial ends" },
        { v: data.subscriptions.find((s: any) => s.status === "active") ? date(data.subscriptions.find((s: any) => s.status === "active").current_period_end) : "–", l: "renews" },
      ]} />
      {owner ? <Panel title="Change plan or solutions">
        <div className="tiers" style={{ border: "1px solid var(--line)" }}>
          {cat.plans.map((p: Plan) => (
            <div key={p.id} className={`tier ${p.id === data.plan ? "pick" : ""}`} style={{ padding: 20 }}>
              <h3>{p.name}</h3>
              <div className="price" style={{ fontSize: 26 }}>{p.price ? fullMoney(p.price.month, cur, true) : "Custom"}</div>
              <div className="per">{p.price ? "per month" : "Contact sales"}</div>
              <ul style={{ margin: "14px 0 18px" }}>{p.features.slice(0, 4).map((f) => <li key={f}>{f}</li>)}</ul>
              {p.self_serve ? <button className={`btn ${p.id === data.plan ? "ghost" : "primary"}`}
                onClick={() => setPick({ plan: p.id, modules: p.id === data.plan ? data.modules : data.modules.filter((m: string) => p.module_choices.includes(m)).slice(0, p.module_slots), interval: "month" })}>
                {p.id === data.plan ? (data.status === "active" ? "Change solutions" : "Pay for this plan") : `Switch to ${p.name}`}</button>
                : <Link className="btn ghost" to="/contact">Talk to sales</Link>}
            </div>
          ))}
        </div>
      </Panel> : <div className="note">Only owners can change the plan.</div>}
      <Panel title="Invoices" flush>
        {!data.invoices.length ? <Empty title="No invoices yet" /> : <table className="t">
          <thead><tr><th>Number</th><th>Period</th><th>Description</th><th className="n">Amount</th><th>Status</th></tr></thead>
          <tbody>{data.invoices.map((i: any) => (
            <tr key={i.id}><td><b>{i.number}</b></td><td>{date(i.period_start)} – {date(i.period_end)}</td><td>{i.lines.map((l: any) => l.description).join(", ")}</td>
              <td className="n">{fullMoney(i.amount_minor, i.currency, true)}</td><td><Status s={i.status} /></td></tr>
          ))}</tbody></table>}
        {data.invoices.some((i: any) => i.status === "open") && <div className="pb"><div className="note warn">Pay open invoices by bank transfer to DataForge Consulting, quoting the invoice number. Your workspace stays active while payment clears.</div></div>}
      </Panel>
      {owner && data.status === "active" && <div><button className="btn danger" onClick={() => confirm("Cancel your subscription? Access ends immediately.") && run(() => api.post("/api/org/billing/cancel"), "Subscription cancelled").then(() => { refresh(); reload(); })}>Cancel subscription</button></div>}
      {pick && <CheckoutModal pick={pick} setPick={setPick} cat={cat} currency={cur} busy={busy} onDone={() => { setPick(null); refresh(); reload(); }} current={data} />}
    </div>
  );
}

function CheckoutModal({ pick, setPick, cat, currency, busy, onDone, current }: any) {
  const { run } = useAction();
  const p: Plan = cat.plans.find((x: Plan) => x.id === pick.plan);
  const same = pick.plan === current.plan && current.status === "active";
  const toggle = (id: string) => {
    let m = pick.modules.includes(id) ? pick.modules.filter((x: string) => x !== id) : [...pick.modules, id];
    if (p.module_slots === 1) m = [id];
    if (m.length <= p.module_slots) setPick({ ...pick, modules: m });
  };
  async function go() {
    if (same) {
      await run(() => api.post("/api/org/billing/modules", { modules: pick.modules }), "Solutions updated");
      return onDone();
    }
    const r: any = await run(() => api.post("/api/org/billing/checkout", pick));
    if (!r) return;
    if (r.mode === "redirect") window.location.href = r.url;
    else onDone();
  }
  return (
    <Modal title={same ? "Change solutions" : `${p.name} plan`} onClose={() => setPick(null)}
      footer={<><button className="btn ghost" onClick={() => setPick(null)}>Cancel</button>
        <button className="btn primary" disabled={busy || pick.modules.length !== p.module_slots} onClick={go}>
          {same ? "Save solutions" : `Continue: ${fullMoney(p.price![pick.interval as "month" | "year"], currency, true)} / ${pick.interval}`}</button></>}>
      {!same && <div className="seg" style={{ marginBottom: 14 }}>
        <button aria-pressed={pick.interval === "month"} onClick={() => setPick({ ...pick, interval: "month" })}>Monthly</button>
        <button aria-pressed={pick.interval === "year"} onClick={() => setPick({ ...pick, interval: "year" })}>Yearly</button>
      </div>}
      <p className="muted">Choose {p.module_slots} solution{p.module_slots === 1 ? "" : "s"} ({pick.modules.length} selected).</p>
      {cat.modules.filter((m: any) => p.module_choices.includes(m.id)).map((m: any) => (
        <label key={m.id} className={`choice ${pick.modules.includes(m.id) ? "on" : ""}`}>
          <input type={p.module_slots === 1 ? "radio" : "checkbox"} checked={pick.modules.includes(m.id)} onChange={() => toggle(m.id)} />
          <div><b>{m.name}</b><small>{m.summary}</small></div>
        </label>
      ))}
    </Modal>
  );
}

// ------------------------------------------------------------------ organisation settings
export function OrgSettings() {
  const { me, refresh } = useSession();
  const { data, reload } = useApi<any>("/api/org");
  const { busy, run } = useAction();
  const [f, setF] = useState<any>(null);
  useEffect(() => { if (data) setF({ name: data.name, country: data.country, segment: data.segment, size: data.size, region: data.region, settings: data.settings || {} }); }, [data]);
  const admin = can(me!.role, "admin");
  if (!f) return <Loading />;
  const s = f.settings;
  return (
    <div className="stack" style={{ maxWidth: 820 }}>
      <PageHead title="Organisation settings" />
      <Panel title="Profile">
        <div className="grid2">
          <Field label="Name"><input disabled={!admin} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Data region" hint="Where this organisation's data is processed"><select disabled={!admin} value={f.region} onChange={(e) => setF({ ...f, region: e.target.value })}>
            <option value="lagos">Nigeria (Lagos)</option><option value="abuja">Nigeria (Abuja)</option><option value="eu-west">Europe (Ireland)</option><option value="af-south">South Africa</option></select></Field>
          <Field label="Segment"><input disabled={!admin} value={f.segment} onChange={(e) => setF({ ...f, segment: e.target.value })} /></Field>
          <Field label="Size"><input disabled={!admin} value={f.size} onChange={(e) => setF({ ...f, size: e.target.value })} /></Field>
        </div>
      </Panel>
      <Panel title="Security and operations">
        <label className="check" style={{ marginBottom: 12 }}><input type="checkbox" disabled={!admin} checked={!!s.require_mfa} onChange={(e) => setF({ ...f, settings: { ...s, require_mfa: e.target.checked } })} />
          <span><b>Require two-factor authentication</b><br /><span className="small muted">Members without it are asked to set it up before they can use any solution.</span></span></label>
        <label className="check" style={{ marginBottom: 16 }}><input type="checkbox" disabled={!admin || data.plan !== "enterprise"} checked={!!s.sso_enforced} onChange={(e) => setF({ ...f, settings: { ...s, sso_enforced: e.target.checked } })} />
          <span><b>Enforce single sign-on</b><br /><span className="small muted">Enterprise. Members sign in through your identity provider.</span></span></label>
        <div className="grid3">
          <Field label="Data retention (days)" hint="Raw source records and readings"><input type="number" disabled={!admin} value={s.data_retention_days || 730} onChange={(e) => setF({ ...f, settings: { ...s, data_retention_days: +e.target.value } })} /></Field>
          <Field label="High rent-risk threshold" hint="Probability that marks a tenant high risk"><input type="number" step="0.01" min="0.05" max="0.9" disabled={!admin} value={s.high_risk_threshold || 0.25} onChange={(e) => setF({ ...f, settings: { ...s, high_risk_threshold: +e.target.value } })} /></Field>
          <Field label="Default zone"><input disabled={!admin} value={s.default_zone || ""} onChange={(e) => setF({ ...f, settings: { ...s, default_zone: e.target.value } })} /></Field>
        </div>
      </Panel>
      {admin && <div><button className="btn primary" disabled={busy} onClick={async () => { await run(() => api.patch("/api/org", f), "Settings saved"); refresh(); reload(); }}>Save settings</button></div>}
      <Panel title="Another organisation">
        <p className="muted">Run a subsidiary or a client portfolio separately. A new organisation starts on a Starter trial, and you can switch between them from the menu.</p>
        <NewOrg />
      </Panel>
    </div>
  );
}

function NewOrg() {
  const [name, setName] = useState("");
  const { refresh } = useSession();
  const { run } = useAction();
  return (
    <form className="row" onSubmit={async (e) => {
      e.preventDefault();
      const r: any = await run(() => api.post("/api/org/new", { name }), "Organisation created");
      if (r) { await api.post("/api/auth/switch-org", { org_id: r.id }); await refresh(); location.href = "/app/get-started"; }
    }}>
      <input style={{ maxWidth: 320 }} required placeholder="Organisation name" value={name} onChange={(e) => setName(e.target.value)} />
      <button className="btn">Create</button>
    </form>
  );
}

// ------------------------------------------------------------------ personal security
export function Security() {
  const { me, refresh } = useSession();
  const { busy, run } = useAction();
  const [setup, setSetup] = useState<any>(null);
  const [code, setCode] = useState("");
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [name, setName] = useState(me!.user!.name);
  const u = me!.user!;
  return (
    <div className="stack" style={{ maxWidth: 720 }}>
      <PageHead title="Your profile and security" />
      <Panel title="Profile">
        <form className="row" onSubmit={async (e) => { e.preventDefault(); await run(() => api.patch("/api/auth/profile", { name }), "Saved"); refresh(); }}>
          <input style={{ maxWidth: 320 }} value={name} onChange={(e) => setName(e.target.value)} aria-label="Name" />
          <button className="btn">Save</button>
        </form>
        <p className="small muted" style={{ marginTop: 10 }}>{u.email} · {u.email_verified ? "email confirmed" : "email not confirmed"}</p>
      </Panel>
      <Panel title="Two-factor authentication">
        {u.mfa_enabled ? <>
          <p><Tag tone="green">On</Tag> Codes from your authenticator app are required at sign-in.</p>
          <form className="row" onSubmit={async (e) => { e.preventDefault(); await run(() => api.post("/api/auth/mfa/disable", { code }), "Two-factor turned off"); setCode(""); refresh(); }}>
            <input style={{ maxWidth: 180 }} inputMode="numeric" placeholder="Current code" value={code} onChange={(e) => setCode(e.target.value)} />
            <button className="btn danger">Turn off</button>
          </form>
        </> : !setup ? <>
          <p className="muted">Protect your account with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password).</p>
          <button className="btn primary" onClick={async () => setSetup(await api.post("/api/auth/mfa/setup"))}>Set up two-factor</button>
        </> : <>
          <p>Add this key to your authenticator app, then enter the 6-digit code it shows.</p>
          <div className="row"><code style={{ fontSize: 15, letterSpacing: 1 }}>{setup.secret.match(/.{1,4}/g).join(" ")}</code><Copy text={setup.secret} /></div>
          <p className="small muted" style={{ marginTop: 8 }}>Or open this link on your phone: <a href={setup.otpauth_uri}>add to authenticator</a></p>
          <form className="row" style={{ marginTop: 10 }} onSubmit={async (e) => { e.preventDefault(); const r = await run(() => api.post("/api/auth/mfa/enable", { code }), "Two-factor is on"); if (r) { setSetup(null); setCode(""); refresh(); } }}>
            <input style={{ maxWidth: 180 }} inputMode="numeric" placeholder="123456" value={code} onChange={(e) => setCode(e.target.value)} autoFocus />
            <button className="btn primary" disabled={busy}>Turn on</button>
          </form>
        </>}
      </Panel>
      <Panel title="Password">
        <form onSubmit={async (e) => { e.preventDefault(); const r = await run(() => api.post("/api/auth/change-password", pw), "Password changed"); if (r) setPw({ current_password: "", new_password: "" }); }}>
          <div className="grid2">
            <Field label="Current password"><input type="password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} autoComplete="current-password" /></Field>
            <Field label="New password"><input type="password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} autoComplete="new-password" /></Field>
          </div>
          <button className="btn">Change password</button>
        </form>
      </Panel>
    </div>
  );
}

// ------------------------------------------------------------------ audit log
export function Audit() {
  const [q, setQ] = useState("");
  const { data, loading } = useApi<any>(`/api/org/audit?limit=300&action=${encodeURIComponent(q)}`, [q]);
  return (
    <div className="stack">
      <PageHead title="Audit log" sub="Every change in this organisation, hash-chained so any alteration of history is detectable."
        actions={data && (data.chain.valid ? <Tag tone="green">Chain intact: {num(data.chain.entries)} entries</Tag> : <Tag tone="red">Chain broken</Tag>)} />
      <div className="row"><select style={{ maxWidth: 260 }} value={q} onChange={(e) => setQ(e.target.value)} aria-label="Filter">
        <option value="">All activity</option>{["auth", "team", "apikey", "billing", "plan", "entity", "registry", "avm", "rentrisk", "index", "privacy", "vacancy", "workspace"].map((x) => <option key={x}>{x}</option>)}
      </select></div>
      <Panel flush>{loading ? <Loading /> : <div className="scroll"><table className="t">
        <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead>
        <tbody>{data?.entries.map((e: any) => (
          <tr key={e.id}><td className="muted" title={e.at}>{ago(e.at)}</td><td>{e.actor}</td><td><code>{e.action}</code></td><td>{e.target}</td>
            <td className="small muted" style={{ maxWidth: 380 }}>{Object.keys(e.detail || {}).length ? JSON.stringify(e.detail).slice(0, 160) : ""}</td></tr>
        ))}</tbody></table></div>}</Panel>
    </div>
  );
}

// ------------------------------------------------------------------ DataForge staff console
export function Admin() {
  const [tab, setTab] = useState<"orgs" | "leads" | "invoices">("orgs");
  const { data: st } = useApi<any>("/api/admin/stats");
  const [q, setQ] = useState("");
  const orgs = useApi<any[]>(`/api/admin/orgs?q=${encodeURIComponent(q)}`, [q]);
  const leads = useApi<any[]>("/api/admin/leads");
  const inv = useApi<any[]>("/api/admin/invoices");
  const { run } = useAction();
  const [edit, setEdit] = useState<any>(null);
  return (
    <div className="stack">
      <PageHead title="Admin console" sub="DataForge staff only: every customer organisation, enterprise leads and invoices." />
      {st && <Figures items={[
        { v: num(st.orgs), l: `organisations (${Object.entries(st.by_plan).map(([k, v]) => `${v} ${k}`).join(", ")})` },
        { v: num(st.users), l: "users" },
        { v: Object.entries(st.mrr_minor).map(([c, v]) => money(v as number, c, true)).join(" + ") || "–", l: "monthly recurring revenue" },
        { v: num(st.leads_open), l: "open leads", flag: st.leads_open > 0 },
        { v: num(st.invoices_open), l: "unpaid invoices", flag: st.invoices_open > 0 },
      ]} />}
      <Tabs tabs={[{ id: "orgs", label: "Organisations" }, { id: "leads", label: "Leads" }, { id: "invoices", label: "Invoices" }]} value={tab} onChange={setTab} />
      {tab === "orgs" && <Panel flush title={<input style={{ maxWidth: 320 }} placeholder="Search organisations" value={q} onChange={(e) => setQ(e.target.value)} />}>
        <div className="scroll"><table className="t">
          <thead><tr><th>Organisation</th><th>Plan</th><th>Status</th><th>Solutions</th><th className="n">Members</th><th className="n">API calls</th><th>Created</th><th /></tr></thead>
          <tbody>{orgs.data?.map((o) => (
            <tr key={o.id}><td><b>{o.name}</b><div className="small muted">{o.slug} · {o.country}</div></td><td>{o.plan}</td><td><Status s={o.status} /></td>
              <td className="small">{o.modules.join(", ")}</td><td className="n">{o.members}</td><td className="n">{num(o.api_calls)}</td><td>{date(o.created_at)}</td>
              <td className="n"><button className="btn sm ghost" onClick={() => setEdit({ ...o })}>Manage</button></td></tr>
          ))}</tbody></table></div>
      </Panel>}
      {tab === "leads" && <Panel flush><table className="t">
        <thead><tr><th>Company</th><th>Contact</th><th>Interest</th><th>Message</th><th>Status</th></tr></thead>
        <tbody>{leads.data?.map((l) => (
          <tr key={l.id}><td><b>{l.company}</b><div className="small muted">{date(l.created_at)}</div></td><td>{l.name}<div className="small"><a href={`mailto:${l.email}`}>{l.email}</a> {l.phone}</div></td>
            <td className="small">{l.plan}{l.modules?.length ? `: ${l.modules.join(", ")}` : ""}</td><td className="small" style={{ maxWidth: 320 }}>{l.message}</td>
            <td><select value={l.status} style={{ height: 30 }} onChange={(e) => run(() => api.patch(`/api/admin/leads/${l.id}`, { status: e.target.value }), e.target.value === "won" ? "Enterprise activated" : "Updated").then(() => { leads.reload(); orgs.reload(); })}>
              {["new", "contacted", "won", "lost"].map((s) => <option key={s}>{s}</option>)}</select></td></tr>
        ))}</tbody></table></Panel>}
      {tab === "invoices" && <Panel flush><table className="t">
        <thead><tr><th>Number</th><th>Organisation</th><th className="n">Amount</th><th>Status</th><th>Created</th><th /></tr></thead>
        <tbody>{inv.data?.map((i) => (
          <tr key={i.id}><td><b>{i.number}</b></td><td>{i.org_name}</td><td className="n">{fullMoney(i.amount_minor, i.currency, true)}</td><td><Status s={i.status} /></td><td>{date(i.created_at)}</td>
            <td className="n">{i.status === "open" && <button className="btn sm primary" onClick={() => confirm(`Mark ${i.number} as paid and activate the plan?`) && run(() => api.post(`/api/admin/invoices/${i.id}/mark-paid`), "Payment recorded, plan active").then(() => { inv.reload(); orgs.reload(); })}>Mark paid</button>}</td></tr>
        ))}</tbody></table></Panel>}
      {edit && <Modal title={`Manage ${edit.name}`} onClose={() => setEdit(null)} footer={<>
        <button className="btn ghost" onClick={() => setEdit(null)}>Close</button>
        <button className="btn primary" onClick={async () => { await run(() => api.patch(`/api/admin/orgs/${edit.id}`, { plan: edit.plan, status: edit.status, extend_trial_days: edit.extend || undefined }), "Saved"); setEdit(null); orgs.reload(); }}>Save</button></>}>
        <div className="grid2">
          <Field label="Plan"><select value={edit.plan} onChange={(e) => setEdit({ ...edit, plan: e.target.value })}>{["starter", "growth", "enterprise"].map((p) => <option key={p}>{p}</option>)}</select></Field>
          <Field label="Status"><select value={edit.status} onChange={(e) => setEdit({ ...edit, status: e.target.value })}>{["trialing", "active", "past_due", "pending_sales", "suspended", "cancelled"].map((p) => <option key={p}>{p}</option>)}</select></Field>
        </div>
        <Field label="Extend trial by (days)"><input type="number" min="0" value={edit.extend || ""} onChange={(e) => setEdit({ ...edit, extend: +e.target.value })} /></Field>
      </Modal>}
    </div>
  );
}
