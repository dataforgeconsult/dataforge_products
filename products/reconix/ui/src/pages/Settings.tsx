import React, { useState } from "react";
import { api, auth } from "../lib/api";
import { Page } from "../components/Page";
import { Field, KeyValues, Spinner, errText, useAsync } from "../components/ui";
import { useUiConfig } from "../App";

const STATUS: Record<string, [string, string]> = {
  active: ["ok", "Active"], grace: ["warn", "Expired, in grace period"], expired: ["bad", "Expired"],
  evaluation: ["idle", "No licence installed"], invalid: ["bad", "Licence not valid"],
};

function Licence({ lic }: { lic: any }) {
  if (lic.loading) return <div className="panel" id="licence"><h2>Licence</h2><Spinner /></div>;
  if (lic.error) return <div className="panel" id="licence"><h2>Licence</h2><div className="notice bad">{errText(lic.error)}</div></div>;
  const l = lic.data;
  const [tone, label] = STATUS[l.status] || ["idle", l.status];
  const fmt = (v: any) => (v === null || v === undefined ? "Unlimited" : v.toLocaleString());
  return (
    <div className="panel" id="licence">
      <div className="panel-head"><h2>Licence: {l.name} edition</h2><span className={`pill ${tone}`}>{label}</span></div>
      {l.message && <div className={`notice ${tone === "ok" ? "info" : tone === "idle" ? "info" : tone}`} style={{ marginBottom: 12 }}>{l.message}</div>}
      <table className="t"><tbody>
        {l.customer && <tr><td>Licensed to</td><td>{l.customer}</td></tr>}
        {l.licence_id && <tr><td>Licence</td><td className="mono">{l.licence_id}</td></tr>}
        {l.expires_at && <tr><td>Expires</td><td>{new Date(l.expires_at).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })}{l.days_left >= 0 ? ` (${l.days_left} days)` : ""}</td></tr>}
        <tr><td>Support</td><td>{l.support}</td></tr>
      </tbody></table>
      <h3 style={{ marginTop: 16 }}>Limits</h3>
      <div className="limits">
        {Object.entries(l.limits).map(([k, v]: any) => {
          const pct = v.limit ? Math.min(100, Math.round(((v.used ?? 0) / v.limit) * 100)) : 0;
          return <div key={k} className="limit">
            <div className="limit-head"><span>{v.label[0].toUpperCase() + v.label.slice(1)}</span><span className="num">{k === "legs_per_recon" ? `most used: ${v.used ?? "–"} of ${fmt(v.limit)}` : `${v.used ?? "–"} / ${fmt(v.limit)}`}</span></div>
            {v.limit ? <div className="limit-bar"><i style={{ width: `${pct}%` }} className={pct >= 90 ? "full" : ""} /></div> : null}
          </div>;
        })}
      </div>
      <h3 style={{ marginTop: 16 }}>Features</h3>
      <ul className="features">
        {Object.entries(l.features).map(([k, f]: any) => <li key={k} className={f.included ? "on" : "off"}>{f.label}<span>{f.included ? "Included" : "Not in this edition"}</span></li>)}
      </ul>
      <p className="muted small" style={{ marginTop: 12 }}>To install or renew a licence, set <code>RECONIX_LICENSE</code> (or <code>RECONIX_LICENSE_FILE</code>) and restart the API and workers. Licences come from DataForge: info@dataforgenigeria.com.</p>
    </div>
  );
}

export default function Settings() {
  const cfg = useUiConfig();
  const ready = useAsync(() => api.ready(), []);
  const models = useAsync(() => api.models(), []);
  const lic = useAsync(() => api.license(), []);
  const [tpl, setTpl] = useState("SELECT * FROM txn WHERE txn_date = '{{ business_date | date_format(\"yyyy-MM-dd\") }}' AND channel IN {{ channels | sql_in }}");
  const [vars, setVars] = useState<Record<string, any>>({ business_date: "2026-11-05", channels: "POS,ATM" });
  const [rendered, setRendered] = useState<any>();
  const [ssh, setSsh] = useState<any>();
  const [sshBusy, setSshBusy] = useState(false);
  const render = async () => { try { setRendered(await api.render(tpl, {}, vars)); } catch (e) { setRendered({ error: errText(e) }); } };
  return (
    <Page title="Settings & tools">
      <div className="grid2" style={{ alignItems: "start" }}>
        <div className="stack">
          <div className="panel"><h2>Platform</h2>
            <table className="t"><tbody>
              <tr><td>Version</td><td>{cfg.version}</td></tr>
              <tr><td>Environment</td><td>{cfg.env}</td></tr>
              <tr><td>Metadata database</td><td>{ready.loading ? <Spinner /> : ready.error ? <span style={{ color: "var(--fail)" }}>{errText(ready.error)}</span> : "Reachable"}</td></tr>
              <tr><td>Signed in as</td><td>{auth.user || "–"}</td></tr>
              <tr><td>API documentation</td><td><a href="/docs" target="_blank" rel="noreferrer">Open Swagger UI</a></td></tr>
            </tbody></table></div>
          <Licence lic={lic} />
          <div className="panel"><h2>AI gateway</h2>
            {models.loading ? <Spinner /> : models.data?.available ? <p>Connected. Available models: {models.data.available.join(", ")}</p>
              : <div className="notice warn">Gateway not reachable{models.data?.error ? `: ${models.data.error}` : ""}. Configured models: {(models.data?.configured || []).join(", ")}</div>}
          </div>
          <div className="panel"><h2>SSH to the Spark master</h2>
            <p className="muted">Checks each configured host and the Reconix version installed there.</p>
            <button className="btn" onClick={async () => { setSshBusy(true); try { setSsh(await api.sshCheck()); } catch (e) { setSsh({ error: errText(e) }); } finally { setSshBusy(false); } }}>{sshBusy && <Spinner />}Run SSH check</button>
            {ssh?.error && <div className="notice warn" style={{ marginTop: 10 }}>{ssh.error}</div>}
            {ssh?.results && <table className="t small" style={{ marginTop: 10 }}><tbody>{ssh.results.map((r: any) => <tr key={r.host}><td>{r.host}</td><td>{r.ok ? "OK" : r.error || r.warnings?.join("; ")}</td></tr>)}</tbody></table>}
          </div>
        </div>
        <div className="panel"><h2>Template playground</h2>
          <p className="muted">Try query formatting, date formatting and concatenation before using them in a recon.</p>
          <Field label="Template"><textarea className="code" rows={4} value={tpl} onChange={(e) => setTpl(e.target.value)} /></Field>
          <Field label="Variables"><KeyValues value={vars} onChange={setVars} /></Field>
          <button className="btn primary" style={{ marginTop: 10 }} onClick={render}>Render</button>
          {rendered && (rendered.error ? <div className="notice bad" style={{ marginTop: 10 }}>{rendered.error}</div> : <pre className="code" style={{ marginTop: 10 }}>{rendered.result}</pre>)}
        </div>
      </div>
    </Page>
  );
}
