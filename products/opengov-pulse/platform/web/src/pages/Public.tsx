import React, { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { PulseMark } from "../components/icons";
import { Field, useToast } from "../components/ui";
import { api, Catalog, fullMoney, Plan } from "../lib/api";
import { useCatalogFor, useSession } from "../lib/session";

// ------------------------------------------------------------------ chrome
function SiteNav() {
  const { me } = useSession();
  return (
    <header className="site-nav">
      <Link to="/" className="brand" style={{ padding: 0 }}><PulseMark /><span><b>OpenGov Pulse</b><small>by DataForge</small></span></Link>
      <nav>
        <a href="/#modules">Modules</a>
        <Link to="/pricing">Pricing</Link>
        <a href="/api/docs">API</a>
        <Link to="/contact">Contact sales</Link>
      </nav>
      <span className="grow" />
      {me?.user ? <Link className="btn" to="/app">Open workspace</Link> : <>
        <Link to="/login">Sign in</Link>
        <Link className="btn primary" to="/signup">Start free trial</Link>
      </>}
    </header>
  );
}

function SiteFoot() {
  return (
    <footer className="site-foot">
      <div className="wrap row between">
        <span>DataForge Consulting · Lagos, Nigeria · <a href="mailto:info@dataforgenigeria.com">info@dataforgenigeria.com</a></span>
        <span className="row" style={{ gap: 20 }}><Link to="/pricing">Pricing</Link><a href="/api/docs">API reference</a><Link to="/legal/privacy">Privacy notice</Link><Link to="/legal/terms">Terms</Link></span>
      </div>
    </footer>
  );
}

// ------------------------------------------------------------------ hero illustration: a governance "pulse"
function PulseIllustration() {
  // Deterministic illustrative series: ordinary days, with flagged spikes marked in red.
  const pts = Array.from({ length: 90 }, (_, i) => 6 + Math.round(4 * Math.sin(i / 5) + ((i * 37) % 7)));
  const flags = new Set([14, 31, 32, 58, 77]);
  const W = 640, H = 240, max = 24;
  const x = (i: number) => 20 + (i / 89) * (W - 40);
  const y = (v: number) => H - 40 - (v / max) * (H - 80);
  const fy = (i: number) => y(pts[i] + (flags.has(i) ? 9 : 0));
  return (
    <figure style={{ margin: 0 }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }} role="img" aria-label="Illustration of daily contract volume with flagged days marked">
        <rect x="0" y="0" width={W} height={H} fill="#fbfafc" />
        {[0.25, 0.5, 0.75].map((f) => <line key={f} x1="20" x2={W - 20} y1={20 + f * (H - 60)} y2={20 + f * (H - 60)} stroke="var(--line-2)" />)}
        <path d={pts.map((_, i) => `${i ? "L" : "M"}${x(i)},${fy(i)}`).join("")} fill="none" stroke="var(--ink)" strokeWidth="2" />
        {pts.map((_, i) => flags.has(i) ? <g key={i}><line x1={x(i)} x2={x(i)} y1={fy(i)} y2={H - 30} stroke="var(--alert)" strokeDasharray="2 3" />
          <circle cx={x(i)} cy={fy(i)} r="5" fill="var(--alert)" /></g> : null)}
        <g transform={`translate(${x(58) - 230} ${fy(58) - 70})`}>
          <rect width="222" height="58" rx="4" fill="#fff" stroke="var(--ink)" />
          <rect width="4" height="58" fill="var(--alert)" />
          <text x="14" y="23" style={{ font: "700 13px Public Sans, sans-serif", fill: "#1b1726" }}>Insulin bought 41% above reference</text>
          <text x="14" y="43" style={{ font: "500 11.5px Public Sans, sans-serif", fill: "#645d72" }}>Ministry of Health · score 82 · in review</text>
        </g>
        <text x="20" y={H - 10} style={{ font: "500 11px Public Sans, sans-serif", fill: "#645d72" }}>90 days of contracts</text>
      </svg>
      <figcaption className="small muted" style={{ marginTop: 8 }}>Illustration. Each portal draws this line from its own procurement data; red marks are anomaly signals.</figcaption>
    </figure>
  );
}

// ------------------------------------------------------------------ landing
export function Landing() {
  const { catalog } = useSession();
  const groups = ["Arms of government", "Sectors", "Citizen channels", "Open data"];
  return (
    <div className="site">
      <SiteNav />
      <main>
        <div className="wrap hero">
          <div>
            <h1>See where public money goes, and what happens next.</h1>
            <p className="lede">OpenGov Pulse puts budgets, contracts, bills, court performance and service delivery in one public portal, flags irregular spending automatically, and gives citizens a safe way to complain or blow the whistle.</p>
            <div className="row">
              <Link className="btn primary lg" to="/signup?plan=pilot">Start a Civic Pilot</Link>
              <Link className="btn ghost lg" to="/pricing">See plans</Link>
            </div>
            <p className="fine">For governments, agencies, legislatures, judiciaries and civil-society groups. {catalog?.trial_days ?? 30}-day trial with realistic sample data.</p>
          </div>
          <PulseIllustration />
        </div>

        <section className="section" id="modules">
          <div className="wrap">
            <h2>Every arm of government. Every sector.</h2>
            <p className="intro">Start with one sector in one jurisdiction, then add the legislature, the courts and every ministry. Each module publishes to the same citizen portal and open data API.</p>
            {groups.map((g) => (
              <div key={g} style={{ marginBottom: 30 }}>
                <h3 style={{ fontSize: 15, color: "var(--muted)", margin: "0 0 8px" }}>{g}</h3>
                <div className="ledger">
                  {(catalog?.modules || []).filter((m: any) => m.group === g).map((m) => (
                    <div key={m.id} className="ledger-row">
                      <div><h3>{m.name}</h3></div>
                      <div><p style={{ margin: 0 }}>{m.summary}</p></div>
                      <div><ul>{m.outcomes.map((o) => <li key={o}>{o}</li>)}</ul></div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </section>

        <section className="section">
          <div className="wrap cols">
            <div>
              <h2>Built so citizens can trust it.</h2>
              <p className="intro">Personal data is redacted automatically before anything is published. Every dataset publication is hashed onto a chain anyone can verify. Whistleblower reports are encrypted in the reporter's browser; not even the platform can read them.</p>
            </div>
            <dl className="kv" style={{ alignSelf: "end", gridTemplateColumns: "190px 1fr", fontSize: 15 }}>
              <dt>Reach</dt><dd>Web portal, plus SMS and USSD for any phone</dd>
              <dt>Integrity</dt><dd>Tamper-evident publication chain and audit log</dd>
              <dt>Privacy</dt><dd>PII redaction, small-number suppression, delayed publication of sensitive rulings</dd>
              <dt>Independence</dt><dd>Multi-stakeholder board and annual audit, published</dd>
            </dl>
          </div>
        </section>

        <section className="section">
          <div className="wrap">
            <h2>Start small. Scale to a nation.</h2>
            <p className="intro">Every tier runs on the same architecture, so a pilot grows into a national deployment without migrating.</p>
            <Tiers />
          </div>
        </section>
      </main>
      <SiteFoot />
    </div>
  );
}

function Tiers({ currency: cur0 = "NGN", onPick }: { currency?: string; onPick?: (p: Plan) => void }) {
  const [currency, setCurrency] = useState(cur0);
  const [interval, setInterval] = useState<"month" | "year">("month");
  const cat = useCatalogFor(currency);
  const nav = useNavigate();
  if (!cat) return null;
  return (
    <div>
      <div className="row between" style={{ marginBottom: 16 }}>
        <div className="seg" role="group" aria-label="Billing period">
          <button aria-pressed={interval === "month"} onClick={() => setInterval("month")}>Monthly</button>
          <button aria-pressed={interval === "year"} onClick={() => setInterval("year")}>Yearly (2 months free)</button>
        </div>
        <div className="seg" role="group" aria-label="Currency">
          {["NGN", "USD"].map((c) => <button key={c} aria-pressed={currency === c} onClick={() => setCurrency(c)}>{c}</button>)}
        </div>
      </div>
      <div className="tiers">
        {cat.plans.map((p) => (
          <div key={p.id} className={`tier ${p.id === "national" ? "pick" : ""}`}>
            <h3>{p.name}</h3>
            <div className="muted">{p.tagline}</div>
            <div className="price">{p.price ? fullMoney(p.price[interval], currency, true) : "Custom"}</div>
            <div className="per">{p.price ? `per ${interval}, billed ${interval === "month" ? "monthly" : "yearly"}` : "Annual agreement with SLA"}</div>
            <ul>{p.features.map((f) => <li key={f}>{f}</li>)}</ul>
            {p.self_serve
              ? <button className={`btn ${p.id === "national" ? "primary" : ""}`} onClick={() => onPick ? onPick(p) : nav(`/signup?plan=${p.id}&currency=${currency}&interval=${interval}`)}>Start {p.name} trial</button>
              : <button className="btn ghost" onClick={() => onPick ? onPick(p) : nav(`/signup?plan=sovereign&currency=${currency}`)}>Talk to us about Sovereign</button>}
          </div>
        ))}
      </div>
    </div>
  );
}

export function Pricing() {
  const { catalog } = useSession();
  const rows: [string, (p: Plan) => React.ReactNode][] = [
    ["Modules", (p) => p.id === "pilot" ? "Budget & procurement + one sector" : p.id === "national" ? "All arms, all sectors, citizen channels, open data" : "Everything, plus governance"],
    ["Jurisdictions", (p) => (p as any).jurisdictions ?? "Unlimited"],
    ["Seats", (p) => p.seats ?? "Unlimited"],
    ["AI anomaly alerts", (p) => ((p as any).flags?.ai_anomalies ? "Included" : "Rule-based flags")],
    ["Open data API", (p) => ((p as any).flags?.public_api ? "Included" : "Portal only")],
    ["USSD and SMS gateway", (p) => ((p as any).flags?.ussd ? "Included" : "–")],
    ["White-label and custom domain", (p) => ((p as any).flags?.white_label ? "Included" : "–")],
    ["Single sign-on", (p) => (p.sso ? "Included" : "–")],
    ["Uptime commitment", (p) => p.sla ?? "Best effort"],
  ];
  return (
    <div className="site">
      <SiteNav />
      <main className="wrap" style={{ padding: "56px 24px" }}>
        <h1 style={{ fontSize: 44, letterSpacing: "-0.03em" }}>Plans and pricing</h1>
        <p className="intro" style={{ fontSize: 17, color: "var(--ink-2)", maxWidth: "44em", margin: "12px 0 30px" }}>
          Start a {catalog?.trial_days ?? 30}-day trial on Civic Pilot or National. Sovereign deployments are scoped with our team.
        </p>
        <Tiers />
        <h2 style={{ margin: "48px 0 14px" }}>Compare plans</h2>
        <div className="panel"><table className="t">
          <thead><tr><th /> {catalog?.plans.map((p) => <th key={p.id}>{p.name}</th>)}</tr></thead>
          <tbody>{rows.map(([label, f]) => <tr key={label}><td><b>{label}</b></td>{catalog?.plans.map((p) => <td key={p.id}>{f(p)}</td>)}</tr>)}</tbody>
        </table></div>
        <h2 style={{ margin: "48px 0 14px" }}>Questions</h2>
        <dl className="kv" style={{ gridTemplateColumns: "280px 1fr", gap: "16px 24px", fontSize: 15 }}>
          <dt>What happens after the trial?</dt><dd>Choose card payment (Paystack or Stripe) or an invoice for bank transfer. Your data is kept for 30 days if you don't continue.</dd>
          <dt>Who can buy it?</dt><dd>Governments and agencies, legislatures, judiciaries, and independent civil-society or media organisations running a transparency portal.</dd>
          <dt>Where is the data stored?</dt><dd>In the region you choose. Sovereign deployments run in your own government cloud or data centre.</dd>
          <dt>Can it be independent of government?</dt><dd>Yes. The Sovereign plan includes the multi-stakeholder board module, and funding can come from grants or a transparency fund.</dd>
        </dl>
      </main>
      <SiteFoot />
    </div>
  );
}

// ------------------------------------------------------------------ sign up (plan -> solutions -> account -> company)
export function Signup() {
  const [qs] = useSearchParams();
  const nav = useNavigate();
  const { refresh, me } = useSession();
  const [currency, setCurrency] = useState(qs.get("currency") || "NGN");
  const cat = useCatalogFor(currency);
  const [step, setStep] = useState(0);
  const [plan, setPlan] = useState(qs.get("plan") || "pilot");
  const [mods, setMods] = useState<string[]>([]);
  const [f, setF] = useState({ name: "", email: "", password: "", company: "", country: "NG", segment: "", size: "", phone: "", message: "", accept_terms: false });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const p = cat?.plans.find((x) => x.id === plan);
  const isEnt = plan === "sovereign";
  const fixed = p ? p.module_slots === 0 : false;
  useEffect(() => { setMods([]); }, [plan]);
  useEffect(() => { if (me?.org) nav("/app"); }, [me, nav]);
  const steps = ["Plan", "Modules", "Your account", "Organisation"];
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setF({ ...f, [k]: e.target.type === "checkbox" ? (e.target as HTMLInputElement).checked : e.target.value });

  function toggle(id: string) {
    if (!p) return;
    if (mods.includes(id)) setMods(mods.filter((m) => m !== id));
    else if (p.module_slots === 1) setMods([id]);
    else if (mods.length < p.module_slots) setMods([...mods, id]);
  }
  function next() {
    setErr("");
    if (step === 1 && !fixed && mods.length !== p?.module_slots) return setErr("Choose the sector for your pilot.");
    if (step === 2) {
      if (f.name.trim().length < 2) return setErr("Enter your name.");
      if (!/^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test(f.email)) return setErr("Enter a valid work email.");
      if (f.password.length < 10) return setErr("Use at least 10 characters for your password.");
    }
    setStep(step + 1);
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    if (!f.accept_terms) return setErr("Please accept the terms and privacy notice.");
    setBusy(true);
    try {
      await api.post("/api/auth/signup", { ...f, plan, modules: mods, currency, interval: qs.get("interval") || "month" });
      await refresh();
      nav("/app/get-started");
    } catch (e: any) {
      setErr(e.message);
      if (/password/i.test(e.message)) setStep(2);
    } finally { setBusy(false); }
  }
  return (
    <div className="authwrap">
      <aside className="authside">
        <Link to="/" className="brand" style={{ color: "#fff", padding: 0 }}><PulseMark /><span><b style={{ color: "#fff" }}>OpenGov Pulse</b><small style={{ color: "#a9a2b8" }}>by DataForge</small></span></Link>
        <div>
          <h2>{isEnt ? "A transparency platform your country owns." : "Your portal is live in under a minute."}</h2>
          <p style={{ marginTop: 14, maxWidth: "30em" }}>{isEnt
            ? "We'll set up an evaluation workspace with every module straight away, and our team will contact you within one business day to scope a white-label deployment."
            : `Try ${p?.name ?? "your plan"} free for ${cat?.trial_days ?? 30} days with sample data, then load your own budgets, contracts and records.`}</p>
        </div>
        <div className="small" style={{ color: "#9fb0a8" }}>Aligned with NDPA 2023, GDPR and open-contracting practice</div>
      </aside>
      <div className="authform">
        <div className="steps">{steps.map((s, i) => <span key={s} className={i === step ? "on" : i < step ? "done" : ""}>{s}</span>)}</div>
        <form onSubmit={submit}>
          {step === 0 && cat && <>
            <h2 style={{ marginBottom: 6 }}>Choose a plan</h2>
            <p className="muted">You can change plans at any time.</p>
            <div className="row" style={{ margin: "6px 0 14px" }}>
              <div className="seg">{["NGN", "USD"].map((c) => <button type="button" key={c} aria-pressed={currency === c} onClick={() => setCurrency(c)}>{c}</button>)}</div>
            </div>
            {cat.plans.map((x) => (
              <div key={x.id} className={`choice ${plan === x.id ? "on" : ""}`} onClick={() => setPlan(x.id)} role="radio" aria-checked={plan === x.id} tabIndex={0}
                onKeyDown={(e) => e.key === "Enter" && setPlan(x.id)}>
                <input type="radio" checked={plan === x.id} readOnly tabIndex={-1} />
                <div className="grow"><b>{x.name}: {x.price ? `${fullMoney(x.price.month, currency, true)} / month` : "custom pricing"}</b><small>{x.tagline} {x.features.slice(0, 2).join(". ")}.</small></div>
              </div>
            ))}
          </>}
          {step === 1 && cat && p && <>
            <h2 style={{ marginBottom: 6 }}>{fixed ? `${p.name} includes these modules` : "Choose your pilot sector"}</h2>
            <p className="muted">{fixed ? "Everything below is switched on for your workspace." : "Budget and procurement tracking is always included. Pick the one sector you want to pilot."}</p>
            {cat.modules.filter((m) => p.module_choices.includes(m.id) || (p as any).fixed_modules?.includes(m.id)).map((m) => {
              const isFixed = fixed || (p as any).fixed_modules?.includes(m.id);
              const on = isFixed || mods.includes(m.id);
              return (
                <div key={m.id} className={`choice ${on ? "on" : ""}`} onClick={() => !isFixed && setMods([m.id])}
                  role="radio" aria-checked={on} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && !isFixed && setMods([m.id])}>
                  <input type={isFixed ? "checkbox" : "radio"} checked={on} readOnly tabIndex={-1} />
                  <div><b>{m.name}{isFixed && !fixed ? " (always included)" : ""}</b><small>{m.summary}</small></div>
                </div>
              );
            })}
          </>}
          {step === 2 && <>
            <h2 style={{ marginBottom: 16 }}>Create your account</h2>
            <Field label="Full name"><input value={f.name} onChange={set("name")} autoComplete="name" autoFocus /></Field>
            <Field label="Work email"><input type="email" value={f.email} onChange={set("email")} autoComplete="email" /></Field>
            <Field label="Password" hint="At least 10 characters, mixing upper and lower case, numbers or symbols.">
              <input type="password" value={f.password} onChange={set("password")} autoComplete="new-password" /></Field>
          </>}
          {step === 3 && <>
            <h2 style={{ marginBottom: 16 }}>About your organisation</h2>
            <Field label="Company name"><input value={f.company} onChange={set("company")} autoComplete="organization" autoFocus /></Field>
            <div className="grid2">
              <Field label="Country"><select value={f.country} onChange={set("country")}>
                {[["NG", "Nigeria"], ["GH", "Ghana"], ["KE", "Kenya"], ["ZA", "South Africa"], ["EG", "Egypt"], ["GB", "United Kingdom"], ["US", "United States"], ["AE", "United Arab Emirates"]].map(([c, n]) => <option key={c} value={c}>{n}</option>)}
              </select></Field>
              <Field label="You are a"><select value={f.segment} onChange={set("segment")}>
                <option value="">Choose one</option>
                {["Federal government", "State government", "Local government", "Ministry, department or agency", "Legislature", "Judiciary", "Civil-society organisation", "Media organisation", "Development partner"].map((x) => <option key={x}>{x}</option>)}
              </select></Field>
            </div>
            <div className="grid2">
              <Field label="Company size"><select value={f.size} onChange={set("size")}>
                <option value="">Choose one</option>{["1-10", "11-50", "51-200", "201-1000", "1000+"].map((x) => <option key={x}>{x}</option>)}
              </select></Field>
              <Field label="Phone (optional)"><input value={f.phone} onChange={set("phone")} autoComplete="tel" /></Field>
            </div>
            {isEnt && <Field label="What would you like to achieve?"><textarea value={f.message} onChange={set("message")} /></Field>}
            <label className="check" style={{ margin: "6px 0 18px" }}>
              <input type="checkbox" checked={f.accept_terms} onChange={set("accept_terms")} />
              <span>I agree to the <Link to="/legal/terms" target="_blank">terms of service</Link> and the <Link to="/legal/privacy" target="_blank">privacy notice</Link>.</span>
            </label>
          </>}
          {err && <p className="err" role="alert">{err}</p>}
          <div className="row between" style={{ marginTop: 18 }}>
            {step > 0 ? <button type="button" className="btn ghost" onClick={() => { setErr(""); setStep(step - 1); }}>Back</button> : <Link to="/login" className="small">I already have an account</Link>}
            {step < 3 ? <button type="button" className="btn primary" onClick={next}>Continue</button>
              : <button className="btn primary" disabled={busy}>{busy ? "Creating workspace…" : isEnt ? "Create evaluation workspace" : "Start free trial"}</button>}
          </div>
        </form>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ sign in & account recovery
function AuthFrame({ title, children, side }: { title: string; children: React.ReactNode; side?: string }) {
  return (
    <div className="authwrap">
      <aside className="authside">
        <Link to="/" className="brand" style={{ padding: 0 }}><PulseMark /><span><b style={{ color: "#fff" }}>OpenGov Pulse</b><small style={{ color: "#a9a2b8" }}>by DataForge</small></span></Link>
        <h2>{side || "Public money, public record."}</h2>
        <div className="small" style={{ color: "#9fb0a8" }}>Need help? info@dataforgenigeria.com</div>
      </aside>
      <div className="authform"><h1 style={{ marginBottom: 22 }}>{title}</h1>{children}</div>
    </div>
  );
}

export function Login() {
  const [qs] = useSearchParams();
  const nav = useNavigate();
  const { refresh } = useSession();
  const [f, setF] = useState({ email: "", password: "", code: "" });
  const [mfa, setMfa] = useState(false);
  const [sso, setSso] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.get("/api/auth/sso/config").then((r) => setSso(r.enabled)).catch(() => {}); }, []);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr("");
    try {
      const r = await api.post("/api/auth/login", f);
      if (r.mfa_required) { setMfa(true); return; }
      await refresh();
      nav(qs.get("next") || "/app");
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <AuthFrame title="Sign in">
      <form onSubmit={submit} style={{ maxWidth: 420 }}>
        {!mfa ? <>
          <Field label="Email"><input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} autoComplete="username" autoFocus /></Field>
          <Field label="Password"><input type="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} autoComplete="current-password" /></Field>
        </> : <Field label="Authentication code" hint="Open your authenticator app and enter the 6-digit code for OpenGov Pulse.">
          <input inputMode="numeric" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} autoComplete="one-time-code" autoFocus /></Field>}
        {err && <p className="err" role="alert">{err}</p>}
        <div className="row between" style={{ marginTop: 6 }}>
          <Link to="/forgot-password" className="small">Forgot password?</Link>
          <button className="btn primary" disabled={busy}>{busy ? "Signing in…" : mfa ? "Verify" : "Sign in"}</button>
        </div>
        {sso && <><hr /><a className="btn ghost" href="/api/auth/sso/start" style={{ width: "100%", justifyContent: "center" }}>Sign in with company SSO</a></>}
        <hr />
        <p className="small muted">New to OpenGov Pulse? <Link to="/signup">Start a free trial</Link></p>
      </form>
    </AuthFrame>
  );
}

export function Forgot() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  return (
    <AuthFrame title="Reset your password">
      {sent ? <div className="note good" style={{ maxWidth: 420 }}>If an account exists for {email}, we've emailed a reset link. It expires in one hour.</div> :
        <form style={{ maxWidth: 420 }} onSubmit={async (e) => { e.preventDefault(); await api.post("/api/auth/forgot-password", { email }).catch(() => {}); setSent(true); }}>
          <Field label="Email"><input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus /></Field>
          <div className="row between"><Link to="/login" className="small">Back to sign in</Link><button className="btn primary">Email me a link</button></div>
        </form>}
    </AuthFrame>
  );
}

export function ResetPassword() {
  const [qs] = useSearchParams();
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [done, setDone] = useState(false);
  return (
    <AuthFrame title="Choose a new password">
      {done ? <div className="stack" style={{ maxWidth: 420 }}><div className="note good">Password changed.</div><Link className="btn primary" to="/login">Sign in</Link></div> :
        <form style={{ maxWidth: 420 }} onSubmit={async (e) => {
          e.preventDefault(); setErr("");
          try { await api.post("/api/auth/reset-password", { token: qs.get("token"), password: pw }); setDone(true); } catch (e: any) { setErr(e.message); }
        }}>
          <Field label="New password" hint="At least 10 characters, mixing upper and lower case, numbers or symbols."><input type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus autoComplete="new-password" /></Field>
          {err && <p className="err">{err}</p>}
          <button className="btn primary">Save password</button>
        </form>}
    </AuthFrame>
  );
}

export function VerifyEmail() {
  const [qs] = useSearchParams();
  const [state, setState] = useState<"busy" | "ok" | string>("busy");
  useEffect(() => { api.post("/api/auth/verify-email", { token: qs.get("token") }).then(() => setState("ok")).catch((e) => setState(e.message)); }, [qs]);
  return (
    <AuthFrame title="Email confirmation">
      {state === "busy" ? <p>Confirming…</p> : state === "ok" ? <div className="stack" style={{ maxWidth: 420 }}><div className="note good">Your email is confirmed.</div><Link className="btn primary" to="/app">Open your workspace</Link></div>
        : <div className="note bad" style={{ maxWidth: 420 }}>{state}</div>}
    </AuthFrame>
  );
}

export function AcceptInvite() {
  const [qs] = useSearchParams();
  const nav = useNavigate();
  const { refresh } = useSession();
  const token = qs.get("token") || "";
  const [info, setInfo] = useState<any>(null);
  const [err, setErr] = useState("");
  const [f, setF] = useState({ name: "", password: "" });
  useEffect(() => { api.get(`/api/auth/invite/${token}`).then(setInfo).catch((e) => setErr(e.message)); }, [token]);
  return (
    <AuthFrame title={info ? `Join ${info.org}` : "Invitation"} side="Your team is already working here.">
      {err && <div className="note bad" style={{ maxWidth: 420 }}>{err}</div>}
      {info && <form style={{ maxWidth: 420 }} onSubmit={async (e) => {
        e.preventDefault(); setErr("");
        try { await api.post("/api/auth/invite/accept", { token, ...f }); await refresh(); nav("/app"); } catch (e: any) { setErr(e.message); }
      }}>
        <p>You've been invited as <b>{info.role.replace("_", " ")}</b> with <b>{info.email}</b>.</p>
        {!info.account_exists && <Field label="Your name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>}
        <Field label={info.account_exists ? "Password for your existing account" : "Choose a password"}>
          <input type="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} autoComplete={info.account_exists ? "current-password" : "new-password"} /></Field>
        <button className="btn primary">Accept invitation</button>
      </form>}
    </AuthFrame>
  );
}

export function Contact() {
  const { catalog } = useSession();
  const toast = useToast();
  const [f, setF] = useState({ company: "", name: "", email: "", phone: "", country: "NG", message: "", modules: [] as string[] });
  const [sent, setSent] = useState(false);
  return (
    <div className="site">
      <SiteNav />
      <main className="wrap cols" style={{ padding: "56px 24px" }}>
        <div>
          <h1 style={{ fontSize: 42, letterSpacing: "-0.03em" }}>Talk to our team</h1>
          <p style={{ fontSize: 17, color: "var(--ink-2)", marginTop: 14, maxWidth: "30em" }}>For Sovereign deployments, national rollouts, white-label portals, USSD gateways or data-sharing agreements. We reply within one business day.</p>
          <p className="muted">Or email <a href="mailto:info@dataforgenigeria.com">info@dataforgenigeria.com</a></p>
        </div>
        <div className="panel"><div className="pb">
          {sent ? <div className="note good">Thanks. We'll be in touch shortly.</div> :
            <form onSubmit={async (e) => {
              e.preventDefault();
              try { await api.post("/api/auth/contact-sales", f); setSent(true); } catch (er: any) { toast(er.message, true); }
            }}>
              <div className="grid2">
                <Field label="Your name"><input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
                <Field label="Company"><input required value={f.company} onChange={(e) => setF({ ...f, company: e.target.value })} /></Field>
                <Field label="Work email"><input required type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
                <Field label="Phone"><input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
              </div>
              <Field label="Modules of interest">
                <div className="grid2" style={{ gap: 6 }}>{catalog?.modules.map((m) => (
                  <label key={m.id} className="check"><input type="checkbox" checked={f.modules.includes(m.id)}
                    onChange={(e) => setF({ ...f, modules: e.target.checked ? [...f.modules, m.id] : f.modules.filter((x) => x !== m.id) })} />{m.short}</label>
                ))}</div>
              </Field>
              <Field label="How can we help?"><textarea value={f.message} onChange={(e) => setF({ ...f, message: e.target.value })} /></Field>
              <button className="btn primary">Send</button>
            </form>}
        </div></div>
      </main>
      <SiteFoot />
    </div>
  );
}

export function Legal({ kind }: { kind: "privacy" | "terms" }) {
  return (
    <div className="site">
      <SiteNav />
      <main className="wrap" style={{ padding: "56px 24px", maxWidth: 780 }}>
        <h1>{kind === "privacy" ? "Privacy notice" : "Terms of service"}</h1>
        <div className="note warn" style={{ margin: "18px 0" }}>Template text. DataForge Consulting must have this reviewed by counsel before production use.</div>
        {kind === "privacy" ? <div className="stack">
          <p>DataForge Consulting ("we") processes personal data on behalf of our customers (as a data processor) and, for account administration, as a data controller, in line with the Nigeria Data Protection Act 2023, the NDPR and, where applicable, the GDPR.</p>
          <p>Customer data is stored in the region the customer selects, encrypted in transit and at rest. Personal fields are tokenised; originals are held in an encrypted vault and can be crypto-shredded on erasure requests.</p>
          <p>Data subjects may request access, rectification, portability or erasure through the customer that holds their data, or by writing to info@dataforgenigeria.com. Requests are answered within 30 days.</p>
          <p>Whistleblower reports are encrypted in the reporter's browser; neither DataForge nor the hosting provider can read them, and no IP addresses are recorded for them. We do not sell personal data.</p>
        </div> : <div className="stack">
          <p>These terms govern use of OpenGov Pulse. Trials last the period shown at sign-up. Paid plans renew each billing period until cancelled from Plan & billing.</p>
          <p>Anomaly signals are statistical indicators for review, not findings of wrongdoing. Portal operators must review signals before drawing conclusions and label unreviewed signals as such.</p>
          <p>Customers are responsible for having a lawful basis to process the personal data they load, and for the accuracy of their source data.</p>
        </div>}
      </main>
      <SiteFoot />
    </div>
  );
}
