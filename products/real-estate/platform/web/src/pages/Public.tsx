import React, { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Beacon } from "../components/icons";
import { Field, useToast } from "../components/ui";
import { api, Catalog, fullMoney, Plan } from "../lib/api";
import { useCatalogFor, useSession } from "../lib/session";

// ------------------------------------------------------------------ chrome
function SiteNav() {
  const { me } = useSession();
  return (
    <header className="site-nav">
      <Link to="/" className="brand" style={{ padding: 0 }}><Beacon /><span><b>DataForge</b><small>Real Estate Suite</small></span></Link>
      <nav>
        <a href="/#solutions">Solutions</a>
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

// ------------------------------------------------------------------ the parcel map (hero)
const PARCELS = [
  { id: "ikoyi", name: "Ikoyi", d: "M70 70 L210 48 L236 150 L96 178 Z", bx: 210, by: 48, val: "₦2.6bn", sub: "Detached, 640 m²" },
  { id: "vi", name: "Victoria Island", d: "M96 178 L236 150 L262 262 L118 288 Z", bx: 236, by: 150, val: "₦312m", sub: "3-bed flat, 190 m²" },
  { id: "lekki1", name: "Lekki Phase 1", d: "M236 150 L392 128 L418 236 L262 262 Z", bx: 392, by: 128, val: "₦168m", sub: "Terrace, 240 m²" },
  { id: "banana", name: "Banana Island", d: "M210 48 L364 26 L392 128 L236 150 Z", bx: 364, by: 26, val: "₦4.1bn", sub: "Detached, 900 m²" },
  { id: "lekki", name: "Lekki", d: "M392 128 L540 108 L560 214 L418 236 Z", bx: 540, by: 108, val: "₦96m", sub: "Flat, 160 m²" },
  { id: "ajah", name: "Ajah", d: "M418 236 L560 214 L584 318 L440 342 Z", bx: 560, by: 214, val: "₦58m", sub: "Terrace, 210 m²" },
];

function ParcelMap() {
  const [hot, setHot] = useState("lekki1");
  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const order = PARCELS.map((p) => p.id);
    const t = window.setInterval(() => setHot((h) => order[(order.indexOf(h) + 1) % order.length]), 2600);
    return () => window.clearInterval(t);
  }, []);
  const p = PARCELS.find((x) => x.id === hot)!;
  return (
    <figure style={{ margin: 0 }}>
      <svg className="plotmap" viewBox="0 0 640 420" role="img" aria-label="Cadastral sketch of Lagos parcels with survey beacons">
        <path className="lagoon" d="M0 330 C120 300 220 372 330 352 C440 332 520 380 640 360 L640 420 L0 420 Z" />
        <path className="road" d="M40 120 C200 100 420 70 620 60" />
        <path className="road" d="M60 236 C220 214 430 190 620 178" />
        {PARCELS.map((x) => (
          <g key={x.id} onMouseEnter={() => setHot(x.id)} style={{ cursor: "pointer" }}>
            <path d={x.d} className={`parcel ${x.id === hot ? "hot" : ""}`} />
            <circle className="beacon" cx={x.bx} cy={x.by} r={5} />
          </g>
        ))}
        {PARCELS.map((x) => {
          const pts = x.d.match(/[\d.]+ [\d.]+/g)!.map((s) => s.split(" ").map(Number));
          const cx = pts.reduce((a, b) => a + b[0], 0) / pts.length, cy = pts.reduce((a, b) => a + b[1], 0) / pts.length;
          return <text key={x.id} className="lbl" x={cx} y={cy} textAnchor="middle">{x.name}</text>;
        })}
        <g transform="translate(398 300)">
          <rect width="226" height="92" rx="4" fill="#fff" stroke="var(--ink)" />
          <rect width="226" height="4" fill="var(--verdigris)" />
          <text className="sub" x="14" y="26">Example valuation · {p.name}</text>
          <text className="val" x="14" y="52">{p.val}</text>
          <text className="sub" x="14" y="72">{p.sub} · 80% band shown in app</text>
        </g>
      </svg>
      <figcaption className="small muted" style={{ marginTop: 8 }}>Illustration. Each parcel is a golden property record; beacons mark verified title corners.</figcaption>
    </figure>
  );
}

// ------------------------------------------------------------------ landing
export function Landing() {
  const { catalog } = useSession();
  return (
    <div className="site">
      <SiteNav />
      <main>
        <div className="wrap hero">
          <div>
            <h1>Property data you can lend, insure and invest against.</h1>
            <p className="lede">Nine production data solutions for African and global property markets. One golden record per property, titles you can verify in seconds, valuations in under a minute, and an index institutions trust.</p>
            <div className="row">
              <Link className="btn primary lg" to="/signup">Start a {catalog?.trial_days ?? 14}-day trial</Link>
              <Link className="btn ghost lg" to="/pricing">See plans</Link>
            </div>
            <p className="fine">No card needed for the trial. Load sample data in one click, or connect your CRM, listings and registry exports.</p>
          </div>
          <ParcelMap />
        </div>

        <section className="section" id="solutions">
          <div className="wrap">
            <h2>Nine solutions on one lakehouse.</h2>
            <p className="intro">Start with one and add more as you grow. Every solution shares the same golden property records, privacy controls, audit trail and API.</p>
            <div className="ledger">
              {(catalog?.modules || []).map((m) => (
                <div key={m.id} className="ledger-row">
                  <div><h3>{m.name}</h3><div className="prob">{m.problem}</div></div>
                  <div><p style={{ margin: "0 0 8px" }}>{m.summary}</p><ul>{m.outcomes.map((o) => <li key={o}>{o}</li>)}</ul></div>
                  <div className="stack-list small muted">{m.stack.join(" / ")}<div style={{ marginTop: 6 }}>Market fit: {m.markets}</div></div>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="section">
          <div className="wrap cols">
            <div>
              <h2>Built for Nigerian realities. Ready for global capital.</h2>
              <p className="intro">Agents capture data with no signal and it syncs conflict-free later. Titles are hashed onto a signed ledger so forgeries fail on sight. Personal data is tokenised under NDPR and GDPR from the first record.</p>
            </div>
            <dl className="kv" style={{ alignSelf: "end", gridTemplateColumns: "190px 1fr", fontSize: 15 }}>
              <dt>Deployment</dt><dd>Our cloud, your cloud, or on-prem Kubernetes</dd>
              <dt>Security</dt><dd>SSO, enforced MFA, per-role access, tamper-evident audit log</dd>
              <dt>Integration</dt><dd>REST API with scoped keys, webhooks, Kafka events, Spark batch jobs</dd>
              <dt>Data residency</dt><dd>Choose the region; your data never trains shared models</dd>
            </dl>
          </div>
        </section>

        <section className="section">
          <div className="wrap">
            <h2>Pick the scope that fits your stage.</h2>
            <p className="intro">Every tier runs on the same production architecture, so moving up never means migrating.</p>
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
          <div key={p.id} className={`tier ${p.id === "growth" ? "pick" : ""}`}>
            <h3>{p.name}</h3>
            <div className="muted">{p.tagline}</div>
            <div className="price">{p.price ? fullMoney(p.price[interval], currency, true) : "Custom"}</div>
            <div className="per">{p.price ? `per ${interval}, billed ${interval === "month" ? "monthly" : "yearly"}` : "Annual agreement with SLA"}</div>
            <ul>{p.features.map((f) => <li key={f}>{f}</li>)}</ul>
            {p.self_serve
              ? <button className={`btn ${p.id === "growth" ? "primary" : ""}`} onClick={() => onPick ? onPick(p) : nav(`/signup?plan=${p.id}&currency=${currency}&interval=${interval}`)}>Start {p.name} trial</button>
              : <button className="btn ghost" onClick={() => onPick ? onPick(p) : nav(`/signup?plan=enterprise&currency=${currency}`)}>Talk to us about Enterprise</button>}
          </div>
        ))}
      </div>
    </div>
  );
}

export function Pricing() {
  const { catalog } = useSession();
  const rows: [string, (p: Plan) => React.ReactNode][] = [
    ["Solutions included", (p) => p.module_slots === 9 ? "All nine" : `${p.module_slots} of ${p.module_choices.length === 9 ? "any nine" : "AVM, price index or entity resolution"}`],
    ["Seats", (p) => p.seats ?? "Unlimited"],
    ["Regions", (p) => p.regions ?? "Unlimited"],
    ["API calls per month", (p) => p.api_calls_month?.toLocaleString() ?? "Unlimited"],
    ["Source records", (p) => p.records?.toLocaleString() ?? "Unlimited"],
    ["Uptime commitment", (p) => p.sla ?? "Best effort"],
    ["Single sign-on (OIDC)", (p) => (p.sso ? "Included" : "–")],
    ["Support", (p) => ({ email: "Email", priority: "Priority", dedicated: "Dedicated team" } as any)[p.support]],
  ];
  return (
    <div className="site">
      <SiteNav />
      <main className="wrap" style={{ padding: "56px 24px" }}>
        <h1 style={{ fontSize: 44, letterSpacing: "-0.03em" }}>Plans and pricing</h1>
        <p className="intro" style={{ fontSize: 17, color: "var(--ink-2)", maxWidth: "44em", margin: "12px 0 30px" }}>
          Start a {catalog?.trial_days ?? 14}-day trial on Starter or Growth. Enterprise is scoped with our team and includes managed operations.
        </p>
        <Tiers />
        <h2 style={{ margin: "48px 0 14px" }}>Compare plans</h2>
        <div className="panel"><table className="t">
          <thead><tr><th /> {catalog?.plans.map((p) => <th key={p.id}>{p.name}</th>)}</tr></thead>
          <tbody>{rows.map(([label, f]) => <tr key={label}><td><b>{label}</b></td>{catalog?.plans.map((p) => <td key={p.id}>{f(p)}</td>)}</tr>)}</tbody>
        </table></div>
        <h2 style={{ margin: "48px 0 14px" }}>Questions</h2>
        <dl className="kv" style={{ gridTemplateColumns: "280px 1fr", gap: "16px 24px", fontSize: 15 }}>
          <dt>What happens after the trial?</dt><dd>Choose card payment (Paystack or Stripe) or an invoice for bank transfer. Your data and trained models are kept for 30 days if you don't continue.</dd>
          <dt>Can I change solutions later?</dt><dd>Yes. Owners can swap solutions within the plan or upgrade at any time from Plan & billing.</dd>
          <dt>Where is my data stored?</dt><dd>In the region you choose. Enterprise can run in your own cloud account or data centre.</dd>
          <dt>Do you train on my data?</dt><dd>No. Models are trained per organisation and never shared.</dd>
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
  const [plan, setPlan] = useState(qs.get("plan") || "growth");
  const [mods, setMods] = useState<string[]>([]);
  const [f, setF] = useState({ name: "", email: "", password: "", company: "", country: "NG", segment: "", size: "", phone: "", message: "", accept_terms: false });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const p = cat?.plans.find((x) => x.id === plan);
  const isEnt = plan === "enterprise";
  useEffect(() => { setMods([]); }, [plan]);
  useEffect(() => { if (me?.org) nav("/app"); }, [me, nav]);
  const steps = ["Plan", "Solutions", "Your account", "Company"];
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
    if (step === 1 && !isEnt && mods.length !== p?.module_slots) return setErr(`Choose ${p?.module_slots} solution${p?.module_slots === 1 ? "" : "s"}.`);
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
        <Link to="/" className="brand" style={{ color: "#fff", padding: 0 }}><Beacon /><span><b style={{ color: "#fff" }}>DataForge</b><small style={{ color: "#9fb0a8" }}>Real Estate Suite</small></span></Link>
        <div>
          <h2>{isEnt ? "Get the full suite, operated for you." : "Your workspace is ready in under a minute."}</h2>
          <p style={{ marginTop: 14, maxWidth: "30em" }}>{isEnt
            ? "We'll set up an evaluation workspace with all nine solutions straight away, and our team will contact you within one business day to scope your environment."
            : `Try ${p?.name ?? "your plan"} free for ${cat?.trial_days ?? 14} days. Load sample data in one click, then connect your own sources.`}</p>
        </div>
        <div className="small" style={{ color: "#9fb0a8" }}>DataForge Consulting · NDPR and GDPR aligned</div>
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
            <h2 style={{ marginBottom: 6 }}>{isEnt ? "All nine solutions are included" : `Pick ${p.module_slots === 1 ? "one solution" : `${p.module_slots} solutions`}`}</h2>
            <p className="muted">{isEnt ? "Tell us which matter most and we'll prioritise them in onboarding." : p.module_slots === 1 ? "Starter includes one of the three core engines." : `${mods.length} of ${p.module_slots} chosen.`}</p>
            {cat.modules.filter((m) => isEnt || p.module_choices.includes(m.id)).map((m) => {
              const on = isEnt || mods.includes(m.id);
              const off = !isEnt && !on && p.module_slots > 1 && mods.length >= p.module_slots;
              return (
                <div key={m.id} className={`choice ${on ? "on" : ""} ${off ? "off" : ""}`} onClick={() => !isEnt && toggle(m.id)}
                  role="checkbox" aria-checked={on} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && !isEnt && toggle(m.id)}>
                  <input type={p.module_slots === 1 ? "radio" : "checkbox"} checked={on} readOnly tabIndex={-1} />
                  <div><b>{m.name}</b><small>{m.summary}</small></div>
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
                {["Developer", "Agency or brokerage", "Bank or mortgage lender", "REIT or fund", "Property manager", "Government or land registry", "Insurer", "PropTech platform"].map((x) => <option key={x}>{x}</option>)}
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
        <Link to="/" className="brand" style={{ padding: 0 }}><Beacon /><span><b style={{ color: "#fff" }}>DataForge</b><small style={{ color: "#9fb0a8" }}>Real Estate Suite</small></span></Link>
        <h2>{side || "One golden record per property. Every decision traceable."}</h2>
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
        </> : <Field label="Authentication code" hint="Open your authenticator app and enter the 6-digit code for DataForge.">
          <input inputMode="numeric" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} autoComplete="one-time-code" autoFocus /></Field>}
        {err && <p className="err" role="alert">{err}</p>}
        <div className="row between" style={{ marginTop: 6 }}>
          <Link to="/forgot-password" className="small">Forgot password?</Link>
          <button className="btn primary" disabled={busy}>{busy ? "Signing in…" : mfa ? "Verify" : "Sign in"}</button>
        </div>
        {sso && <><hr /><a className="btn ghost" href="/api/auth/sso/start" style={{ width: "100%", justifyContent: "center" }}>Sign in with company SSO</a></>}
        <hr />
        <p className="small muted">New to DataForge? <Link to="/signup">Start a free trial</Link></p>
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
          <p style={{ fontSize: 17, color: "var(--ink-2)", marginTop: 14, maxWidth: "30em" }}>For Enterprise, government registries, data partnerships or deployments in your own cloud. We reply within one business day.</p>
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
              <Field label="Solutions of interest">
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
          <p>We do not sell personal data and we do not use customer data to train models for other customers.</p>
        </div> : <div className="stack">
          <p>These terms govern use of the DataForge Real Estate Suite. Trials last the period shown at sign-up. Paid plans renew each billing period until cancelled from Plan & billing.</p>
          <p>Valuations, risk scores and indices are decision support. They do not replace professional valuation, credit assessment or legal title searches.</p>
          <p>Customers are responsible for having a lawful basis to process the personal data they load, and for the accuracy of their source data.</p>
        </div>}
      </main>
      <SiteFoot />
    </div>
  );
}
