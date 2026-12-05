import React, { useState } from "react";
import { api, auth } from "../lib/api";
import { Field, Spinner, errText } from "../components/ui";
import { Logo } from "../App";

export default function Login({ cfg, onDone }: { cfg: any; onDone: () => void }) {
  const [key, setKey] = useState("");
  const [user, setUser] = useState(auth.user);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr("");
    auth.set(key.trim(), user.trim());
    try { await api.recons(); onDone(); } catch (e2: any) { auth.clear(); setErr(e2.status === 401 ? "That API key was not accepted. Check it with your platform administrator." : errText(e2)); }
    finally { setBusy(false); }
  };
  return (
    <div className="login">
      <div className="left">
        <div className="brand" style={{ border: 0, padding: 0 }}><Logo cfg={cfg} /></div>
        <div>
          <h1>{cfg.product_name || "Reconix"} reconciliation platform</h1>
          <p style={{ maxWidth: "46ch", marginTop: 12 }}>Onboard reconciliations, follow every run stage by stage, and work through breaks across switch, core banking and settlement data.</p>
        </div>
        <div className="small">v{cfg.version}{cfg.env ? ` · ${cfg.env}` : ""}</div>
      </div>
      <div className="right">
        <form onSubmit={submit} className="stack">
          <h2>Sign in</h2>
          <Field label="Your name or staff ID" help="Recorded on runs, versions and approvals"><input value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" /></Field>
          <Field label="API key" required><input type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="current-password" /></Field>
          {err && <div className="notice bad">{err}</div>}
          <button className="btn primary" disabled={busy || !key}>{busy && <Spinner />}Sign in</button>
        </form>
      </div>
    </div>
  );
}
