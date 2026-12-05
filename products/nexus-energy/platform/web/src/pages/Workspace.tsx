import React, { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { MODULE_NAV, PageHead } from "../components/Shell";
import { BarList, Copy, Empty, ErrorNote, Field, Figures, LineChart, Loading, Modal, Panel, Spark, Status, Tabs, Tag, useAction, useApi, useToast } from "../components/ui";
import { ago, api, date, fullMoney, money, num, pct, Plan } from "../lib/api";
import { can, useCatalogFor, useSession } from "../lib/session";

// ------------------------------------------------------------------ onboarding checklist
export function GetStarted() {
  const { me, refresh, catalog } = useSession();
  const { busy, run } = useAction();
  const nav = useNavigate();
  const toast = useToast();
  const org = me!.org!;
  const { data: o, reload } = useApi<any>("/api/org");
  const steps = o?.onboarding || {};
  const [result, setResult] = useState<any>(null);
  async function sample() {
    const r = await run(() => api.post("/api/c/sample-data"), "Sample data loaded and every check run");
    if (r) { setResult(r); reload(); }
  }
  async function mark(step: string) { await api.post("/api/org/onboarding", { step }); reload(); }
  const items = [
    { k: "profile", t: "Create your workspace", d: `${org.name} on the ${org.plan} plan.`, done: true },
    { k: "modules", t: "Your modules", d: org.modules.map((m) => (catalog?.modules.find((x) => x.id === m) as any)?.code || m).join(", "), done: true, link: "/app/settings/billing" },
    { k: "structure", t: "Add your facilities", d: "Fields, flow stations, terminals, depots, plants or distribution networks. Your plan counts these.", link: "/app/master" },
    { k: "data", t: "Load data", d: "Load a sample operator (sensor history, wells and logs, flaring and satellite passes, a pipeline with a live leak, tanker trips and 600 meters) and run every check, or upload your own files from each module.", action: <button className="btn sm primary" disabled={busy} onClick={sample}>{busy ? "Loading, about 30 seconds…" : "Load sample data"}</button> },
    { k: "team", t: "Invite your team", d: "Engineers and analysts, viewers for management, and field inspectors, who only ever see the inspection app.", link: "/app/settings/team" },
    { k: "api", t: "Connect a device", d: "Issue a key to a SCADA gateway, DAS interrogator, tanker tracker or meter head-end so data arrives on its own.", link: "/app/master" },
  ];
  if (!o) return <Loading />;
  return (
    <div style={{ maxWidth: 820 }} className="stack">
      <PageHead title="Get started" sub="Six steps from an empty workspace to your first alert. Most teams finish in an afternoon." />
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
      <PageHead title="API keys" sub={<>Connect historians, ERPs (SAP PM, Maximo), BI tools and your own scripts. Send the key as <code>X-API-Key</code>. Full reference at <a href="/api/docs" target="_blank">/api/docs</a>.</>} />
      <Panel title="Create a key">
        <form onSubmit={async (e) => {
          e.preventDefault();
          const r = await run(() => api.post("/api/org/api-keys", { name, scopes }));
          if (r) { setCreated(r.key); setName(""); reload(); }
        }}>
          <div className="grid2">
            <Field label="Name" hint="Where it's used, e.g. 'IFMIS nightly export'"><input required value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="Access">
              <select value={scopes.join(",")} onChange={(e) => setScopes(e.target.value.split(","))}>
                <option value="*">All modules, read and write</option>
                <option value="read,*">All modules, read only</option>
                {catalog?.modules.map((m) => <option key={m.id} value={`${m.id},write`}>{m.short} only</option>)}
              </select>
            </Field>
          </div>
          <button className="btn primary" disabled={busy}>Create key</button>
        </form>
        {created && <div className="note warn" style={{ marginTop: 14 }}>
          <b>Copy this key now. It won't be shown again.</b><div className="row" style={{ marginTop: 8 }}><code>{created}</code><Copy text={created} /></div>
          <pre className="code" style={{ marginTop: 10 }}>{`curl ${location.origin}/api/c/executive/anomalies -H "X-API-Key: ${created}"`}</pre>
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
        { v: data.modules.length, l: "modules included" },
        { v: data.trial_ends_at ? date(data.trial_ends_at) : "–", l: "trial ends" },
        { v: data.subscriptions.find((s: any) => s.status === "active") ? date(data.subscriptions.find((s: any) => s.status === "active").current_period_end) : "–", l: "renews" },
      ]} />
      {owner ? <Panel title="Change plan">
        <div className="tiers" style={{ border: "1px solid var(--line)" }}>
          {cat.plans.map((p: Plan) => (
            <div key={p.id} className={`tier ${p.id === data.plan ? "pick" : ""}`} style={{ padding: 20 }}>
              <h3>{p.name}</h3>
              <div className="price" style={{ fontSize: 26 }}>{p.price ? fullMoney(p.price.month, cur, true) : "Custom"}</div>
              <div className="per">{p.price ? "per month" : "Contact sales"}</div>
              <ul style={{ margin: "14px 0 18px" }}>{p.features.slice(0, 4).map((f) => <li key={f}>{f}</li>)}</ul>
              {p.self_serve ? <button className={`btn ${p.id === data.plan ? "ghost" : "primary"}`}
                onClick={() => setPick({ plan: p.id, modules: p.module_slots === 0 ? [] : (p.id === data.plan ? data.modules : data.modules).filter((m: string) => p.module_choices.includes(m)).slice(0, p.module_slots), interval: "month" })}>
                {p.id === data.plan ? (data.status === "active" ? (p.module_slots ? "Change modules" : "Current plan") : "Pay for this plan") : `Switch to ${p.name}`}</button>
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
      await run(() => api.post("/api/org/billing/modules", { modules: pick.modules }), "Modules updated");
      return onDone();
    }
    const r: any = await run(() => api.post("/api/org/billing/checkout", pick));
    if (!r) return;
    if (r.mode === "redirect") window.location.href = r.url;
    else onDone();
  }
  return (
    <Modal title={same ? "Change modules" : `${p.name} plan`} onClose={() => setPick(null)}
      footer={<><button className="btn ghost" onClick={() => setPick(null)}>Cancel</button>
        <button className="btn primary" disabled={busy || pick.modules.length !== p.module_slots} onClick={go}>
          {same ? "Save" : `Continue: ${fullMoney(p.price![pick.interval as "month" | "year"], currency, true)} / ${pick.interval}`}</button></>}>
      {!same && <div className="seg" style={{ marginBottom: 14 }}>
        <button aria-pressed={pick.interval === "month"} onClick={() => setPick({ ...pick, interval: "month" })}>Monthly</button>
        <button aria-pressed={pick.interval === "year"} onClick={() => setPick({ ...pick, interval: "year" })}>Yearly</button>
      </div>}
      <p className="muted">{p.module_slots === 0 ? "Every module below is included." : `Choose ${p.module_slots} modules. ${pick.modules.length} chosen. Data from a module you switch off is kept.`}</p>
      {cat.modules.filter((m: any) => p.module_choices.includes(m.id)).map((m: any) => p.module_slots === 0 ? <div key={m.id} className="choice on"><div><b>{m.code}</b></div></div> : (
        <label key={m.id} className={`choice ${pick.modules.includes(m.id) ? "on" : ""}`}>
          <input type={p.module_slots === 1 ? "radio" : "checkbox"} checked={pick.modules.includes(m.id)} onChange={() => toggle(m.id)} />
          <div><b>{m.code} <span style={{ fontWeight: 400, color: "var(--muted)" }}>· {m.short}</span></b><small>{m.summary}</small></div>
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
  const num = (k: string) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, settings: { ...s, [k]: +e.target.value } });
  return (
    <div className="stack" style={{ maxWidth: 820 }}>
      <PageHead title="Organisation settings" />
      <Panel title="Profile">
        <div className="grid2">
          <Field label="Name"><input disabled={!admin} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Data region" hint="Where this organisation's data is processed"><select disabled={!admin} value={f.region} onChange={(e) => setF({ ...f, region: e.target.value })}>
            <option value="lagos">Nigeria (Lagos)</option><option value="abuja">Nigeria (Abuja)</option><option value="af-south">South Africa</option><option value="eu-west">Europe (Ireland)</option><option value="gov-cloud">Your government cloud</option></select></Field>
          <Field label="Segment"><input disabled={!admin} value={f.segment} onChange={(e) => setF({ ...f, segment: e.target.value })} /></Field>
          <Field label="Size"><input disabled={!admin} value={f.size} onChange={(e) => setF({ ...f, size: e.target.value })} /></Field>
        </div>
      </Panel>
      <Panel title="Security">
        <label className="check" style={{ marginBottom: 12 }}><input type="checkbox" disabled={!admin} checked={!!s.require_mfa} onChange={(e) => setF({ ...f, settings: { ...s, require_mfa: e.target.checked } })} />
          <span><b>Require two-factor authentication</b><br /><span className="small muted">Strongly recommended for anyone who can settle trips, approve regulator returns or issue device keys.</span></span></label>
        <label className="check"><input type="checkbox" disabled={!admin || data.plan === "modules"} checked={!!s.sso_enforced} onChange={(e) => setF({ ...f, settings: { ...s, sso_enforced: e.target.checked } })} />
          <span><b>Enforce single sign-on</b><br /><span className="small muted">Suite and Enterprise. Staff sign in through your company identity provider (field inspectors keep passwords).</span></span></label>
      </Panel>
      <Panel title="Checks and thresholds">
        <h3 className="group-label">Optimus-PROD</h3>
        <div className="grid3">
          <Field label="Failure alert threshold" hint="A work order opens when the 7-day failure probability reaches this"><input type="number" min="0.05" max="0.99" step="0.05" disabled={!admin} value={s.failure_alert_threshold ?? 0.5} onChange={num("failure_alert_threshold")} /></Field>
        </div>
        <h3 className="group-label">Sentinel-PIPE</h3>
        <div className="grid3">
          <Field label="Leak imbalance (%)" hint="Flow in minus flow out, as a share of throughput"><input type="number" min="0.2" max="20" step="0.1" disabled={!admin} value={s.leak_imbalance_pct ?? 2} onChange={num("leak_imbalance_pct")} /></Field>
          <Field label="…for at least (minutes)"><input type="number" min="1" max="60" disabled={!admin} value={s.leak_persist_minutes ?? 3} onChange={num("leak_persist_minutes")} /></Field>
        </div>
        <h3 className="group-label">Fuel-Chain</h3>
        <div className="grid3">
          <Field label="Volume tolerance (%)" hint="Shortfalls within this settle automatically. Use your contract figure."><input type="number" min="0" max="5" step="0.05" disabled={!admin} value={s.volume_tolerance_pct ?? 0.5} onChange={num("volume_tolerance_pct")} /></Field>
          <Field label="Route corridor (km)" hint="Further than this from the planned route is a deviation"><input type="number" min="0.2" max="50" step="0.5" disabled={!admin} value={s.route_corridor_km ?? 3} onChange={num("route_corridor_km")} /></Field>
          <Field label="Unplanned stop (minutes)"><input type="number" min="5" max="600" disabled={!admin} value={s.stop_minutes ?? 20} onChange={num("stop_minutes")} /></Field>
        </div>
        <h3 className="group-label">Flare-Guard</h3>
        <div className="grid3">
          <Field label="Intensity cap (mscf per bbl)"><input type="number" min="0" max="50" step="0.05" disabled={!admin} value={s.flare_cap_intensity ?? 0.5} onChange={num("flare_cap_intensity")} /></Field>
          <Field label="Penalty rate (USD/mscf)" hint="Empty: the 2018 regulation rates by production class"><input type="number" min="0" max="100" step="0.1" disabled={!admin} value={s.flare_penalty_usd_per_mscf ?? ""} placeholder="by class"
            onChange={(e) => setF({ ...f, settings: { ...s, flare_penalty_usd_per_mscf: e.target.value === "" ? null : +e.target.value } })} /></Field>
          <Field label="tCO₂e per mscf avoided" hint="Set by your registry methodology"><input type="number" min="0.01" max="0.5" step="0.001" disabled={!admin} value={s.tco2e_per_mscf ?? 0.066} onChange={num("tco2e_per_mscf")} /></Field>
          <Field label="Carbon price (USD/t)"><input type="number" min="0" max="1000" disabled={!admin} value={s.carbon_price_usd ?? 12} onChange={num("carbon_price_usd")} /></Field>
        </div>
        <h3 className="group-label">Reservoir AI</h3>
        <div className="grid3">
          <Field label="Economic limit (bbl/d)" hint="Remaining reserves count down to this rate"><input type="number" min="0" max="1000" disabled={!admin} value={s.economic_limit_bpd ?? 10} onChange={num("economic_limit_bpd")} /></Field>
          <Field label="Formation water Rw (ohm-m)" hint="Used in Archie's equation for water saturation"><input type="number" min="0.005" max="2" step="0.005" disabled={!admin} value={s.archie_rw ?? 0.05} onChange={num("archie_rw")} /></Field>
        </div>
        <h3 className="group-label">Revenue-Shield</h3>
        <div className="grid3">
          <Field label="Theft threshold (0–100)" hint="Meters at or above this are queued for inspection"><input type="number" min="10" max="100" disabled={!admin} value={s.theft_threshold ?? 60} onChange={num("theft_threshold")} /></Field>
          <Field label="Back-billing months" hint="Used to estimate what an inspection recovers"><input type="number" min="1" max="36" disabled={!admin} value={s.backbill_months ?? 6} onChange={num("backbill_months")} /></Field>
        </div>
        <Field label="Tariff by band (₦/kWh)" hint="Set the rates currently approved for your area. The defaults are placeholders.">
          <div className="row">{["A", "B", "C", "D", "E"].map((b) => <label key={b} className="row small" style={{ gap: 6 }}>Band {b}<input type="number" min="1" style={{ width: 90 }} disabled={!admin}
            value={(s.tariff_ngn_kwh || {})[b] ?? ""} placeholder={String({ A: 209.5, B: 63, C: 50, D: 43, E: 32 }[b])}
            onChange={(e) => { const t = { ...(s.tariff_ngn_kwh || {}) }; if (e.target.value === "") delete t[b]; else t[b] = +e.target.value; setF({ ...f, settings: { ...s, tariff_ngn_kwh: t } }); }} /></label>)}</div>
        </Field>
      </Panel>
      <Webhooks settings={s} admin={admin} onChange={(alert_webhooks: any[]) => setF({ ...f, settings: { ...s, alert_webhooks } })} />
      {admin && <div><button className="btn primary" disabled={busy} onClick={async () => { await run(() => api.patch("/api/org", f), "Settings saved"); refresh(); reload(); }}>Save settings</button></div>}
      <Panel title="Another organisation">
        <p className="muted">Run another subsidiary or asset separately. A new workspace starts on a Modules trial with Optimus-PROD and Sentinel-PIPE (change them under Plan & billing), and you can switch between workspaces from the menu.</p>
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
        <option value="">All activity</option>{["auth", "team", "apikey", "billing", "plan", "anomaly", "executive", "bill", "comment", "ruling", "grievance", "whistle", "opendata", "document", "structure", "workspace"].map((x) => <option key={x}>{x}</option>)}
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
          <Field label="Plan"><select value={edit.plan} onChange={(e) => setEdit({ ...edit, plan: e.target.value })}>{["modules", "suite", "enterprise"].map((p) => <option key={p}>{p}</option>)}</select></Field>
          <Field label="Status"><select value={edit.status} onChange={(e) => setEdit({ ...edit, status: e.target.value })}>{["trialing", "active", "past_due", "pending_sales", "suspended", "cancelled"].map((p) => <option key={p}>{p}</option>)}</select></Field>
        </div>
        <Field label="Extend trial by (days)"><input type="number" min="0" value={edit.extend || ""} onChange={(e) => setEdit({ ...edit, extend: +e.target.value })} /></Field>
      </Modal>}
    </div>
  );
}

function Webhooks({ settings, admin, onChange }: { settings: any; admin: boolean; onChange: (v: any[]) => void }) {
  const hooks: any[] = settings.alert_webhooks || [];
  const [n, setN] = useState({ url: "", kind: "slack", events: ["maintenance", "leak", "interference", "fuel"] as string[] });
  return (
    <Panel title="Alert channels">
      <p className="small muted">Predictive maintenance, leak, third-party activity and fuel dispute alerts are posted to these URLs: a Slack incoming webhook, or your SMS / WhatsApp provider's or any HTTPS endpoint (JSON body). Save settings to apply.</p>
      {hooks.length > 0 && <table className="t" style={{ marginBottom: 12 }}><tbody>{hooks.map((h, i) => <tr key={i}><td className="small"><code>{h.url.slice(0, 60)}</code></td><td>{h.kind}</td><td className="small">{(h.events || []).join(", ") || "all"}</td>
        <td className="n">{admin && <button className="linkbtn small" onClick={() => onChange(hooks.filter((_, j) => j !== i))}>Remove</button>}</td></tr>)}</tbody></table>}
      {admin && <div className="row">
        <input style={{ maxWidth: 360 }} placeholder="https://hooks.slack.com/services/…" value={n.url} onChange={(e) => setN({ ...n, url: e.target.value })} />
        <select style={{ width: 120 }} value={n.kind} onChange={(e) => setN({ ...n, kind: e.target.value })}><option value="slack">Slack</option><option value="generic">JSON</option></select>
        {["maintenance", "leak", "interference", "fuel"].map((ev) => <label key={ev} className="check small"><input type="checkbox" checked={n.events.includes(ev)} onChange={(e) => setN({ ...n, events: e.target.checked ? [...n.events, ev] : n.events.filter((x) => x !== ev) })} />{ev}</label>)}
        <button className="btn sm" disabled={!/^https:\/\//.test(n.url)} onClick={() => { onChange([...hooks, n]); setN({ ...n, url: "" }); }}>Add</button>
      </div>}
    </Panel>
  );
}
