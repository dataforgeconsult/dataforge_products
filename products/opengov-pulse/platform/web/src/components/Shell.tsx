import React, { useState } from "react";
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { can, useSession } from "../lib/session";
import { Icon, PulseMark } from "./icons";
import { Loading, useToast } from "./ui";

export const MODULE_NAV: { id: string; path: string; icon: keyof typeof Icon; group: string }[] = [
  { id: "executive", path: "executive", icon: "executive", group: "Arms of government" },
  { id: "legislative", path: "legislative", icon: "legislative", group: "Arms of government" },
  { id: "judicial", path: "judicial", icon: "judicial", group: "Arms of government" },
  { id: "health", path: "health", icon: "health", group: "Sectors" },
  { id: "education", path: "education", icon: "education", group: "Sectors" },
  { id: "infrastructure", path: "infrastructure", icon: "infrastructure", group: "Sectors" },
  { id: "defense", path: "defence", icon: "defense", group: "Sectors" },
  { id: "grievances", path: "grievances", icon: "grievances", group: "Citizen channels" },
  { id: "whistleblower", path: "whistleblower", icon: "whistleblower", group: "Citizen channels" },
  { id: "scorecard", path: "scorecard", icon: "scorecard", group: "Citizen channels" },
  { id: "open_data", path: "open-data", icon: "open_data", group: "Publishing" },
  { id: "governance", path: "governance", icon: "governance", group: "Publishing" },
];

export function Shell() {
  const { me, catalog, loading, refresh } = useSession();
  const [open, setOpen] = useState(false);
  const nav = useNavigate();
  const loc = useLocation();
  const toast = useToast();
  if (loading) return <Loading />;
  if (!me?.user) return <Navigate to={`/login?next=${encodeURIComponent(loc.pathname)}`} replace />;
  if (!me.org && !me.user.is_superadmin) return <Navigate to="/signup" replace />;
  const org = me.org;
  const mods = new Set(org?.modules || []);
  const name = (id: string) => catalog?.modules.find((m) => m.id === id)?.short || id;
  const trialDays = org?.trial_ends_at ? Math.ceil((new Date(org.trial_ends_at).getTime() - Date.now()) / 86400000) : null;

  async function switchOrg(id: string) {
    await api.post("/api/auth/switch-org", { org_id: id });
    await refresh();
    nav("/app");
  }
  async function logout() {
    await api.post("/api/auth/logout");
    await refresh();
    nav("/login");
  }
  return (
    <div className="shell">
      <aside className={`side ${open ? "open" : ""}`} onClick={() => setOpen(false)}>
        <Link to="/app" className="brand">
          <PulseMark />
          <span><b>OpenGov Pulse</b><small>Transparency console</small></span>
        </Link>
        {me.orgs.length > 1 && (
          <div className="orgpick" onClick={(e) => e.stopPropagation()}>
            <select aria-label="Organisation" value={org?.id || ""} onChange={(e) => switchOrg(e.target.value)}>
              {me.orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
          </div>
        )}
        <nav className="nav">
          {org && <>
            <NavLink to="/app" end><Icon.overview />Overview</NavLink>
            {!org.settings?.onboarding_dismissed && <NavLink to="/app/get-started"><Icon.start />Get started</NavLink>}
            <NavLink to="/app/structure"><Icon.structure />Agencies & regions</NavLink>
            <a href={`/p/${org.slug}`} target="_blank" rel="noreferrer"><Icon.portal />Public portal</a>
            {["Arms of government", "Sectors", "Citizen channels", "Publishing"].map((g) => (
              <React.Fragment key={g}>
                <h6>{g}</h6>
                {MODULE_NAV.filter((m) => m.group === g && (mods.has(m.id) || m.id !== "governance")).map((m) => {
                  const I = Icon[m.icon];
                  const has = mods.has(m.id) || m.id === "open_data";
                  return (
                    <NavLink key={m.id} to={`/app/${m.path}`} className={({ isActive }) => `${isActive ? "active" : ""} ${has ? "" : "locked"}`}>
                      <I />{name(m.id)}{!has && <span className="lock">Upgrade</span>}
                    </NavLink>
                  );
                })}
              </React.Fragment>
            ))}
            <h6>Workspace</h6>
            <NavLink to="/app/settings/team"><Icon.team />Team</NavLink>
            {can(me.role, "admin") && <NavLink to="/app/settings/api-keys"><Icon.key />API keys</NavLink>}
            <NavLink to="/app/settings/billing"><Icon.billing />Plan & billing</NavLink>
            <NavLink to="/app/settings/organisation"><Icon.settings />Settings</NavLink>
            {can(me.role, "admin") && <NavLink to="/app/settings/audit"><Icon.audit />Audit log</NavLink>}
          </>}
          {me.user.is_superadmin && <><h6>DataForge staff</h6><NavLink to="/app/admin"><Icon.admin />Admin console</NavLink></>}
        </nav>
        <div className="foot">
          <div style={{ fontWeight: 600 }}>{me.user.name || me.user.email}</div>
          <div className="muted small">{me.user.email}</div>
          <div className="row" style={{ marginTop: 8, gap: 14 }}>
            <Link to="/app/settings/security" className="small">Security</Link>
            <button className="linkbtn small" onClick={logout}>Sign out</button>
          </div>
        </div>
      </aside>
      <div className="main">
        {org?.status === "trialing" && trialDays !== null && (
          <div className="trialbar">
            <span><b>{catalog?.plans.find((p) => p.id === org.plan)?.name || org.plan} trial</b>: {trialDays > 0 ? `${trialDays} day${trialDays === 1 ? "" : "s"} left` : "ended"}.</span>
            {can(me.role, "owner") && <Link to="/app/settings/billing">Choose how to pay</Link>}
          </div>
        )}
        {me.user && !me.user.email_verified && (
          <div className="trialbar" style={{ background: "var(--sky-wash)", borderColor: "#c6d8e7" }}>
            <span>Confirm your email address to keep access after the trial.</span>
            <button className="linkbtn" onClick={async () => { await api.post("/api/auth/resend-verification"); toast("Verification email sent"); }}>Resend email</button>
          </div>
        )}
        <div className="topbar">
          <button className="btn ghost sm menu-btn" onClick={() => setOpen(true)} aria-label="Menu"><Icon.menu /></button>
          <b>{org?.name || "OpenGov Pulse"}</b>
          {org && <span className="tag plum">{catalog?.plans.find((p) => p.id === org.plan)?.name || org.plan}</span>}
          <span className="grow" />
          <a href="/api/docs" target="_blank" rel="noreferrer" className="small">API reference</a>
          <a href={`mailto:${catalog?.support_email || "info@dataforgenigeria.com"}`} className="small">Support</a>
        </div>
        <div className="content"><Outlet /></div>
      </div>
    </div>
  );
}

export function PageHead({ title, sub, actions }: { title: string; sub?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="pagehead">
      <div><h1>{title}</h1>{sub && <p>{sub}</p>}</div>
      {actions && <div className="row">{actions}</div>}
    </div>
  );
}

/** Wraps a solution page: shows an upgrade panel when the plan doesn't include it. */
export function ModuleGate({ id, children }: { id: string; children: React.ReactNode }) {
  const { me, catalog } = useSession();
  const m = catalog?.modules.find((x) => x.id === id);
  if (me?.org?.modules.includes(id) || me?.user?.is_superadmin || id === "open_data") return <>{children}</>;
  const cur = catalog?.plans.find((p) => p.id === me?.org?.plan);
  const onPlan = !!cur?.module_choices.includes(id);
  const plans = catalog?.plans.filter((p) => p.module_choices.includes(id)).map((p) => p.name) || [];
  return (
    <div style={{ maxWidth: 720 }}>
      <PageHead title={m?.name || id} sub={m?.summary} />
      <div className="panel"><div className="pb stack">
        <div className="note warn">{onPlan
          ? `${m?.name} isn't the sector you chose for your ${cur?.name}. Swap sectors, or move to National for every sector and all three arms of government.`
          : `${m?.name} isn't available on ${cur?.name}. It's included in ${plans.join(" and ")}.`}</div>
        <ul>{m?.outcomes.map((o) => <li key={o}>{o}</li>)}</ul>
        <div className="row">
          {can(me?.role || "", "owner") ? <Link className="btn primary" to="/app/settings/billing">{onPlan ? "Change sector" : "Change plan"}</Link> : <span className="muted">Ask an owner of {me?.org?.name} to change the plan.</span>}
          <Link className="btn ghost" to="/contact">Talk to us</Link>
        </div>
      </div></div>
    </div>
  );
}
