import React, { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { NexusMark } from "../components/icons";
import { Field, useToast } from "../components/ui";
import { api, Catalog, fullMoney, Plan } from "../lib/api";
import { useCatalogFor, useSession } from "../lib/session";

// ------------------------------------------------------------------ chrome
function SiteNav() {
  const { me } = useSession();
  return (
    <header className="site-nav">
      <Link to="/" className="brand" style={{ padding: 0 }}><NexusMark /><span><b>Nexus Energy</b><small>by DataForge</small></span></Link>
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

// ------------------------------------------------------------------ hero: the value chain, drawn as a process schematic
type Node = { id: string; tag: string; name: string; v: string; note: string; alert?: boolean };
const CHAIN: Node[] = [
  { id: "reservoir", tag: "Reservoir AI", name: "Obodo field, 18 wells", v: "520k bbl", note: "P50 still to produce from OB-13" },
  { id: "optimus", tag: "Optimus-PROD", name: "P-104B water pump", v: "99%", note: "chance it trips within 7 days", alert: true },
  { id: "sentinel", tag: "Sentinel-PIPE", name: "Trans-Delta line, 126 km", v: "2 min", note: "to find a leak near km 60", alert: true },
  { id: "fuelchain", tag: "Fuel-Chain", name: "Apapa depot to 18 stations", v: "3 trips", note: "diverted, valve opened, now disputed", alert: true },
  { id: "flare", tag: "Flare-Guard", name: "Four stacks, two fields", v: "9 days", note: "metered far below what the satellite saw", alert: true },
  { id: "revenue", tag: "Revenue-Shield", name: "Ikeja North, 600 meters", v: "46", note: "meters bypassed or tampered with", alert: true },
];

function NodeLabel({ n, x, y, anchor = "middle" }: { n: Node; x: number; y: number; anchor?: "start" | "middle" | "end" }) {
  return (
    <a href={`#m-${n.id}`}>
      <text x={x} y={y} textAnchor={anchor} className="tag-l">{n.tag}</text>
      <text x={x} y={y + 16} textAnchor={anchor} className="t1">{n.name}</text>
      <text x={x} y={y + 40} textAnchor={anchor} className={`v ${n.alert ? "al" : ""}`}>{n.v}</text>
      <text x={x} y={y + 56} textAnchor={anchor} className="t2">{n.note}</text>
    </a>
  );
}

function ValueChain() {
  const n = Object.fromEntries(CHAIN.map((c) => [c.id, c]));
  return (
    <figure style={{ margin: 0 }}>
      <div className="sheet" role="img" aria-label="Schematic of an energy value chain: well, pump, pipeline, depot, tanker and station, with gas going to a flare and to power, then to customer meters. Each module watches one part.">
        <svg viewBox="0 0 1200 380">
          {/* reservoir */}
          <g className="ln thin">{[318, 330, 342, 354].map((y, i) => <path key={y} d={`M24 ${y} C 70 ${y - 6 + i}, 140 ${y + 6}, 210 ${y - 2}`} />)}</g>
          <path className="ln" d="M110 92 V 336" />
          <path className="ln" d="M101 98 h18 M101 106 h18 M106 92 h8" />
          <NodeLabel n={n.reservoir} x={126} y={176} anchor="start" />
          {/* liquids line */}
          <path className="pipe" d="M110 128 H 800" />
          <path className="flow" d="M110 128 H 800" />
          <circle className="eq" cx={220} cy={128} r={16} /><path className="ln" d="M212 138 L 220 118 L 228 138 Z" />
          <NodeLabel n={n.optimus} x={220} y={36} />
          {[380, 500, 700].map((x) => <rect key={x} className="eq" x={x - 7} y={121} width={14} height={14} />)}
          <path d="M580 140 l-7 12 h14 z" fill="var(--alert)" />
          <text x={580} y={166} textAnchor="middle" className="seg-l">km 60</text>
          <path className="ln thin" d="M350 146 H 760" strokeDasharray="2 4" />
          <text x={764} y={150} className="seg-l">fibre</text>
          <NodeLabel n={n.sentinel} x={540} y={36} />
          {/* depot, road, tanker, station */}
          <path className="eq" d="M800 150 V 104 Q 830 92 860 104 V 150 Z" />
          <path className="ln thin" d="M860 150 H 1110" />
          <rect className="eq" x={924} y={124} width={50} height={20} rx={3} /><rect className="eq" x={974} y={130} width={16} height={14} />
          <circle className="eq" cx={936} cy={148} r={4} /><circle className="eq" cx={980} cy={148} r={4} />
          <circle cx={949} cy={118} r={4} className="flame" />
          <path className="ln" d="M1062 112 h56 M1068 112 v38 M1112 112 v38" /><rect className="eq" x={1082} y={128} width={14} height={22} />
          <NodeLabel n={n.fuelchain} x={1000} y={36} />
          <text x={830} y={168} textAnchor="middle" className="seg-l">depot</text>
          <text x={1090} y={168} textAnchor="middle" className="seg-l">station</text>
          {/* gas: to flare and to power, then to meters */}
          <path className="ln" d="M330 128 V 282 H 530" />
          <path className="ln" d="M400 282 V 222" strokeWidth={2.4} />
          <path className="flame" d="M400 220 c-6 0 -9 -4 -9 -9 c0 -6 6 -9 9 -16 c3 7 9 10 9 16 c0 5 -3 9 -9 9 z" />
          <NodeLabel n={n.flare} x={420} y={196} anchor="start" />
          <rect className="eq" x={530} y={260} width={60} height={44} rx={2} /><circle className="ln" cx={560} cy={282} r={11} fill="none" />
          <text x={560} y={322} textAnchor="middle" className="seg-l">gas to power</text>
          <path className="elec" d="M590 282 H 778 M 806 282 H 1076" />
          <circle className="eq" cx={784} cy={282} r={11} /><circle className="eq" cx={800} cy={282} r={11} fill="none" />
          <text x={792} y={312} textAnchor="middle" className="seg-l">transformer</text>
          {[950, 1000, 1050].map((x) => <rect key={x} x={x - 6} y={274} width={12} height={16} rx={1.5} className="eq" style={x === 1050 ? { fill: "var(--alert)", stroke: "var(--alert)" } : undefined} />)}
          <NodeLabel n={n.revenue} x={1000} y={196} />
          {/* title block */}
          <g transform="translate(870 330)">
            <rect x={0} y={0} width={310} height={38} className="ln thin" fill="var(--paper)" />
            <path className="ln thin" d="M200 0 V 38" />
            <text x={10} y={16} className="tb"><tspan className="tbb">Nexus Energy</tspan> · value chain</text>
            <text x={10} y={31} className="tb">Sample workspace, invented figures</text>
            <text x={210} y={16} className="tb">Sheet 1 of 1</text>
            <text x={210} y={31} className="tb">Six modules</text>
          </g>
        </svg>
      </div>
      <ol className="chain-mobile" style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {CHAIN.map((c) => <li key={c.id}><b>{c.tag}</b><span className="v" style={c.alert ? { color: "var(--alert)" } : undefined}>{c.v}</span><small>{c.name}: {c.note}</small></li>)}
      </ol>
      <p className="sheet-note">An illustration of what the sample workspace shows on day one. Names, places and figures are invented.</p>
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
        <div className="wrap hero2">
          <h1>One watch over the barrel, from reservoir to the customer's meter.</h1>
          <p className="lede">Nexus Energy reads the sensors, logs, satellite passes, tanker trackers and meters you already have, and tells your team which machine will fail, which pipe is leaking, which stack is under-reported, which tanker was diverted and which meter is bypassed, early enough to act.</p>
          <div className="row">
            <Link className="btn primary lg" to="/signup?plan=modules">Start with two modules</Link>
            <Link className="btn ghost lg" to="/pricing">See plans</Link>
          </div>
          <p className="fine">For producers, pipeline operators, fuel marketers and distribution companies. {catalog?.trial_days ?? 14}-day trial with a sample operator already loaded.</p>
        </div>
        <div className="wrap" style={{ paddingBottom: 64 }}><ValueChain /></div>

        <section className="section" id="modules">
          <div className="wrap">
            <h2>Six modules along the value chain.</h2>
            <p className="intro">Each module stands on its own. Together they share facilities, devices, alerts and one signed ledger, so the barrel you lose in a pipeline and the one you lose on a tanker show up on the same page.</p>
            <div className="segcols">
              {["Upstream", "Midstream", "Downstream"].map((g) => (
                <div key={g}>
                  <h3 className="seg-h">{g}</h3>
                  {(catalog?.modules || []).filter((m) => m.group === g).map((m) => (
                    <div key={m.id} className="mod" id={`m-${m.id}`}>
                      <span className="code">{m.code}</span>
                      <h4>{m.short}</h4>
                      <p>{m.summary}</p>
                      <ul>{m.outcomes.map((o) => <li key={o}>{o}</li>)}</ul>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="section">
          <div className="wrap cols">
            <div>
              <h2>Built for the data you actually have.</h2>
              <p className="intro">Historian exports, LAS files from the 1990s, spreadsheets from the depot, a fibre interrogator that speaks its own dialect. The platform takes each as it is, keeps its fingerprint, and says how sure it is about every answer.</p>
            </div>
            <dl className="kv" style={{ alignSelf: "end", gridTemplateColumns: "150px 1fr", fontSize: 15 }}>
              <dt>Field devices</dt><dd>SCADA gateways, DAS interrogators, tanker trackers and meter head-ends post with their own keys</dd>
              <dt>Files</dt><dd>CSV, Excel, JSON and LAS 2.0, with a template for every upload</dd>
              <dt>Offline</dt><dd>Inspectors work without signal for days; results sync without conflicts</dd>
              <dt>Evidence</dt><dd>Fuel and carbon records on a hash-chained ledger signed with your own key</dd>
              <dt>Deployment</dt><dd>Our cloud, your cloud, or on premises and air-gapped</dd>
            </dl>
          </div>
        </section>

        <section className="section">
          <div className="wrap">
            <h2>Start with the loss that hurts most.</h2>
            <p className="intro">Pick any two modules to prove value on one asset base, grow to four, or run all six on your own infrastructure.</p>
            <Tiers />
          </div>
        </section>
      </main>
      <SiteFoot />
    </div>
  );
}

function Tiers({ currency: cur0 = "USD", onPick }: { currency?: string; onPick?: (p: Plan) => void }) {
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
          {["USD", "NGN"].map((c) => <button key={c} aria-pressed={currency === c} onClick={() => setCurrency(c)}>{c}</button>)}
        </div>
      </div>
      <div className="tiers">
        {cat.plans.map((p) => (
          <div key={p.id} className={`tier ${p.id === "suite" ? "pick" : ""}`}>
            <h3>{p.name}</h3>
            <div className="muted">{p.tagline}</div>
            <div className="price">{p.price ? fullMoney(p.price[interval], currency, true) : "Custom"}</div>
            <div className="per">{p.price ? `per ${interval}, billed ${interval === "month" ? "monthly" : "yearly"}` : "Annual agreement with SLA"}</div>
            <ul>{p.features.map((f) => <li key={f}>{f}</li>)}</ul>
            {p.self_serve
              ? <button className={`btn ${p.id === "suite" ? "primary" : ""}`} onClick={() => onPick ? onPick(p) : nav(`/signup?plan=${p.id}&currency=${currency}&interval=${interval}`)}>Start {p.name} trial</button>
              : <button className="btn ghost" onClick={() => onPick ? onPick(p) : nav(`/signup?plan=${p.id}&currency=${currency}`)}>Talk to us about {p.name}</button>}
          </div>
        ))}
      </div>
    </div>
  );
}

export function Pricing() {
  const { catalog } = useSession();
  const yes = (b: any) => (b ? "Included" : "–");
  const rows: [string, (p: Plan) => React.ReactNode][] = [
    ["Modules", (p) => p.module_slots ? `Any ${p.module_slots} of 6` : "All 6"],
    ["Facilities, fields or networks", (p) => p.facilities?.toLocaleString() ?? "Unlimited"],
    ["Team seats", (p) => p.seats?.toLocaleString() ?? "Unlimited"],
    ["API calls per month", (p) => p.api_calls_month ? `${(p.api_calls_month / 1e6).toLocaleString()} million` : "Unlimited"],
    ["On-premise or air-gapped", (p) => yes((p as any).flags?.on_prem)],
    ["Single sign-on", (p) => yes(p.sso)],
    ["Uptime commitment", (p) => p.sla ?? "Best effort"],
    ["Support", (p) => p.support],
  ];
  return (
    <div className="site">
      <SiteNav />
      <main className="wrap" style={{ padding: "56px 24px" }}>
        <h1 style={{ fontSize: 44, letterSpacing: "-0.03em" }}>Plans and pricing</h1>
        <p className="intro" style={{ fontSize: 17, color: "var(--ink-2)", maxWidth: "44em", margin: "12px 0 30px" }}>
          Start a {catalog?.trial_days ?? 14}-day trial on Modules or Suite. Enterprise deployments, including on-premise, are scoped with our team.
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
          <dt>What counts as a facility?</dt><dd>A field, flow station, terminal, depot, plant or distribution network. Machines, wells, pipelines, tankers and meters within it are not counted.</dd>
          <dt>Can we change modules later?</dt><dd>Yes, from Plan & billing. Data from a module you switch off is kept and comes back if you switch it on again.</dd>
          <dt>Does our data leave the country?</dt><dd>Only if you choose a region outside it. Enterprise can run entirely on your own infrastructure.</dd>
          <dt>How do devices connect?</dt><dd>Each device gets its own key and posts JSON to one endpoint per data stream. Most SCADA and historian gateways can do this without custom code.</dd>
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
  const [currency, setCurrency] = useState(qs.get("currency") || "USD");
  const cat = useCatalogFor(currency);
  const [step, setStep] = useState(0);
  const [plan, setPlan] = useState(qs.get("plan") || "modules");
  const [mods, setMods] = useState<string[]>([]);
  const [f, setF] = useState({ name: "", email: "", password: "", company: "", country: "NG", segment: "", size: "", phone: "", message: "", accept_terms: false });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const p = cat?.plans.find((x) => x.id === plan);
  const isEnt = p ? !p.self_serve : false;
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
    if (step === 1 && !fixed && mods.length !== p?.module_slots) return setErr(`Choose ${p?.module_slots} modules (${mods.length} chosen).`);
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
        <Link to="/" className="brand" style={{ color: "#fff", padding: 0 }}><NexusMark /><span><b style={{ color: "#fff" }}>Nexus Energy</b><small style={{ color: "#9cc3c3" }}>by DataForge</small></span></Link>
        <div>
          <h2>{isEnt ? "All six modules, on the infrastructure you choose." : "See your own losses within a week."}</h2>
          <p style={{ marginTop: 14, maxWidth: "30em" }}>{isEnt
            ? "We'll set up an evaluation workspace with every module straight away, and our team will contact you within one business day to scope the deployment."
            : `Try ${p?.name ?? "your plan"} free for ${cat?.trial_days ?? 14} days on a sample operator, then connect your own facilities, devices and files.`}</p>
        </div>
        <div className="small" style={{ color: "#9cc3c3" }}>Aligned with NDPA 2023 and GDPR</div>
      </aside>
      <div className="authform">
        <div className="steps">{steps.map((s, i) => <span key={s} className={i === step ? "on" : i < step ? "done" : ""}>{s}</span>)}</div>
        <form onSubmit={submit}>
          {step === 0 && cat && <>
            <h2 style={{ marginBottom: 6 }}>Choose a plan</h2>
            <p className="muted">You can change plans at any time.</p>
            <div className="row" style={{ margin: "6px 0 14px" }}>
              <div className="seg">{["USD", "NGN"].map((c) => <button type="button" key={c} aria-pressed={currency === c} onClick={() => setCurrency(c)}>{c}</button>)}</div>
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
            <h2 style={{ marginBottom: 6 }}>{fixed ? `${p.name} includes these modules` : "Choose your modules"}</h2>
            <p className="muted">{fixed ? "Everything below is switched on for your workspace." : `Pick ${p.module_slots}. ${mods.length} of ${p.module_slots} chosen.`}</p>
            {cat.modules.filter((m) => p.module_choices.includes(m.id) || (p as any).fixed_modules?.includes(m.id)).map((m) => {
              const isFixed = fixed || (p as any).fixed_modules?.includes(m.id);
              const on = isFixed || mods.includes(m.id);
              return (
                <div key={m.id} className={`choice ${on ? "on" : ""} ${!on && !isFixed && mods.length >= p.module_slots ? "off" : ""}`} onClick={() => !isFixed && toggle(m.id)}
                  role="checkbox" aria-checked={on} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && !isFixed && toggle(m.id)}>
                  <input type="checkbox" checked={on} readOnly tabIndex={-1} />
                  <div><b>{m.code} <span style={{ fontWeight: 400, color: "var(--muted)" }}>· {m.group}</span></b><small>{m.summary}</small></div>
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
                {["Oil and gas producer", "Pipeline or midstream operator", "Refiner or fuel marketer", "Electricity distribution company", "Power generator", "Regulator or government", "Other"].map((x) => <option key={x}>{x}</option>)}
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
        <Link to="/" className="brand" style={{ padding: 0 }}><NexusMark /><span><b style={{ color: "#fff" }}>Nexus Energy</b><small style={{ color: "#9cc3c3" }}>by DataForge</small></span></Link>
        <h2>{side || "Every barrel, every kilowatt-hour, accounted for."}</h2>
        <div className="small" style={{ color: "#9cc3c3" }}>Need help? info@dataforgenigeria.com</div>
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
        </> : <Field label="Authentication code" hint="Open your authenticator app and enter the 6-digit code for Nexus Energy.">
          <input inputMode="numeric" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} autoComplete="one-time-code" autoFocus /></Field>}
        {err && <p className="err" role="alert">{err}</p>}
        <div className="row between" style={{ marginTop: 6 }}>
          <Link to="/forgot-password" className="small">Forgot password?</Link>
          <button className="btn primary" disabled={busy}>{busy ? "Signing in…" : mfa ? "Verify" : "Sign in"}</button>
        </div>
        {sso && <><hr /><a className="btn ghost" href="/api/auth/sso/start" style={{ width: "100%", justifyContent: "center" }}>Sign in with company SSO</a></>}
        <hr />
        <p className="small muted">New to Nexus Energy? <Link to="/signup">Start a free trial</Link></p>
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
          <p style={{ fontSize: 17, color: "var(--ink-2)", marginTop: 14, maxWidth: "30em" }}>For Enterprise and on-premise deployments, SCADA and historian connections, regulator reporting or a pilot on one asset. We reply within one business day.</p>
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
                    onChange={(e) => setF({ ...f, modules: e.target.checked ? [...f.modules, m.id] : f.modules.filter((x) => x !== m.id) })} />{m.code}</label>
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
          <p>Customer data is stored in the region the customer selects and encrypted in transit. Passwords are hashed with scrypt; API keys and device keys are stored only as fingerprints.</p>
          <p>Data subjects may request access, rectification, portability or erasure through the customer that holds their data, or by writing to info@dataforgenigeria.com. Requests are answered within 30 days.</p>
          <p>Inspectors' locations are recorded only with each result they submit, to show the visit happened at the meter; the inspection app does not track them between jobs. Electricity customers' names, meter numbers, consumption and payment records are processed for the distribution company that holds them, under its instructions. Tanker positions are processed for the fuel marketer that operates the trip. We do not sell personal data.</p>
        </div> : <div className="stack">
          <p>These terms govern use of Nexus Energy. Trials last the period shown at sign-up. Paid plans renew each billing period until cancelled from Plan & billing.</p>
          <p>Theft scores, trip disputes, leak alarms, failure probabilities and satellite discrepancies are indicators for review, not findings against any person or company. Customers must verify them, for example by inspection, before acting against a customer, carrier, employee or contractor, or reporting to a regulator.</p>
          <p>Flare penalty rates, carbon factors, tariffs and report layouts shipped with the product are defaults to check against current rules; customers are responsible for the rates and methods used in any filing or disclosure.</p>
          <p>Customers are responsible for having a lawful basis to process the personal data they load, and for the accuracy of their source data.</p>
        </div>}
      </main>
      <SiteFoot />
    </div>
  );
}
