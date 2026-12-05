import React, { createContext, useContext, useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { api, auth } from "./lib/api";
import { useAsync } from "./components/ui";
import Dashboard from "./pages/Dashboard";
import Login from "./pages/Login";
import { ReconDetail, ReconList } from "./pages/Recons";
import Wizard from "./pages/Wizard";
import { RunDetail, RunList } from "./pages/Runs";
import Schedules from "./pages/Schedules";
import Connections from "./pages/Connections";
import { DraftDetail, Drafts } from "./pages/Ai";
import Alerts from "./pages/Alerts";
import Settings from "./pages/Settings";

export const UiConfig = createContext<any>({});
export const useUiConfig = () => useContext(UiConfig);

export function Logo({ cfg }: { cfg: any }) {
  const [ok, setOk] = useState(true);
  return ok && cfg.logo_url ? <img src={cfg.logo_url} alt={cfg.brand_name || "Logo"} onError={() => setOk(false)} /> :
    <div style={{ color: "#fff", fontWeight: 600, fontSize: 18 }}>{cfg.brand_name}</div>;
}

function Shell({ children, cfg }: { children: React.ReactNode; cfg: any }) {
  const alerts = useAsync(() => api.reconAlertsAll(), [], { poll: 60000 });
  const unacked = (alerts.data || []).filter((a: any) => !a.acknowledged).length;
  const loc = useLocation();
  useEffect(() => { document.title = `${cfg.product_name || "Reconix"}${cfg.brand_name ? " · " + cfg.brand_name : ""}`; }, [cfg]);
  const L = ({ to, label, end, badge }: any) => <NavLink to={to} end={end}>{label}{badge ? <span className="count">{badge}</span> : null}</NavLink>;
  return (
    <div className="shell">
      <aside className="side">
        <div className="brand">
          <Logo cfg={cfg} />
          <div className="product">{cfg.product_name || "Reconix"}</div>
          <div className="env">Reconciliation platform{cfg.env ? ` · ${cfg.env}` : ""}</div>
          {cfg.edition && <NavLink to="/settings#licence" className="edition">{cfg.edition.name} edition</NavLink>}
        </div>
        <nav className="nav" aria-label="Main">
          <L to="/" end label="Overview" />
          <L to="/recons" label="Reconciliations" />
          <L to="/runs" label="Runs" />
          <L to="/schedules" label="Schedules" />
          <L to="/alerts" label="Alerts" badge={unacked || 0} />
          <div className="sep" />
          <L to="/connections" label="Connections" />
          <L to="/ai/drafts" label="AI config drafts" />
          <L to="/settings" label="Settings & tools" />
        </nav>
        <div className="side-foot">
          <div>{auth.user || "Signed in"}</div>
          <button onClick={() => { auth.clear(); window.location.href = "/"; }}>Sign out</button>
          <div style={{ marginTop: 6 }}>v{cfg.version}</div>
        </div>
      </aside>
      <main className="main" key={loc.pathname.split("/")[1]}>
        {cfg.edition && ["grace", "expired", "invalid"].includes(cfg.edition.status) && cfg.edition.message &&
          <div className={`notice ${cfg.edition.status === "grace" ? "warn" : "bad"} licence-banner`} role="status">{cfg.edition.message}</div>}
        {children}
      </main>
    </div>
  );
}

export default function App() {
  const cfg = useAsync(() => api.uiConfig(), []);
  const [authed, setAuthed] = useState<boolean>(!!auth.key);
  useEffect(() => {
    const h = () => setAuthed(false);
    window.addEventListener("reconix:unauthorized", h);
    return () => window.removeEventListener("reconix:unauthorized", h);
  }, []);
  const c = cfg.data || {};
  if (cfg.loading) return null;
  if (!authed && c.auth_required !== false) return <UiConfig.Provider value={c}><Login cfg={c} onDone={() => setAuthed(true)} /></UiConfig.Provider>;
  return (
    <UiConfig.Provider value={c}>
      <Shell cfg={c}>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/recons" element={<ReconList />} />
          <Route path="/recons/new" element={<Wizard />} />
          <Route path="/recons/:id" element={<ReconDetail />} />
          <Route path="/recons/:id/edit" element={<Wizard />} />
          <Route path="/runs" element={<RunList />} />
          <Route path="/runs/:rid" element={<RunDetail />} />
          <Route path="/schedules" element={<Schedules />} />
          <Route path="/connections" element={<Connections />} />
          <Route path="/ai/drafts" element={<Drafts />} />
          <Route path="/ai/drafts/:id" element={<DraftDetail />} />
          <Route path="/alerts" element={<Alerts />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/" />} />
        </Routes>
      </Shell>
    </UiConfig.Provider>
  );
}
