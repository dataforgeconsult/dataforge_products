import React, { useState } from "react";
import { useParams } from "react-router-dom";
import { TradeMark } from "../components/icons";
import { Field } from "../components/ui";
import { api, date } from "../lib/api";

const TONE: Record<string, string> = { genuine: "genuine", expired: "warn", diverted: "warn", unknown: "bad", conflict: "bad", over_scanned: "bad", tampered: "warn" };
const HEAD: Record<string, string> = { genuine: "Genuine code", expired: "Past its expiry date", diverted: "Made for another market", unknown: "This code was never issued",
  conflict: "This code may have been copied", over_scanned: "This code may have been copied", tampered: "We can't confirm this code right now" };

export function Verify() {
  const { slug = "" } = useParams();
  const [code, setCode] = useState("");
  const [share, setShare] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function check(e: React.FormEvent) {
    e.preventDefault();
    setErr(""); setRes(null); setBusy(true);
    let loc = "";
    if (share && navigator.geolocation) {
      const p = await new Promise<GeolocationPosition | null>((ok) => navigator.geolocation.getCurrentPosition(ok, () => ok(null), { timeout: 8000 }));
      if (p) loc = `&lat=${p.coords.latitude.toFixed(3)}&lon=${p.coords.longitude.toFixed(3)}`;       // ~100 m: enough to place a market, not a person
    }
    try { setRes(await api.get(`/api/public/${slug}/verify?code=${encodeURIComponent(code)}${loc}`)); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <div className="verify">
      <div className="row" style={{ gap: 10, marginBottom: 26 }}><TradeMark /><b>Check a product code</b></div>
      <h1 style={{ fontSize: 28, marginBottom: 8 }}>Is this pack genuine?</h1>
      <p className="muted">Type the batch code printed on the pack. We check it against the manufacturer's sealed register.</p>
      <form onSubmit={check} style={{ marginTop: 18 }}>
        <Field label="Code on the pack"><input required value={code} onChange={(e) => setCode(e.target.value)} placeholder="NG-12345-X" autoCapitalize="characters" style={{ fontSize: 18 }} /></Field>
        <label className="check" style={{ marginBottom: 16 }}><input type="checkbox" checked={share} onChange={(e) => setShare(e.target.checked)} />
          <span>Share my approximate location to help find fakes (optional)</span></label>
        <button className="btn primary lg" disabled={busy} style={{ width: "100%", justifyContent: "center" }}>{busy ? "Checking…" : "Check code"}</button>
      </form>
      {err && <p className="err" style={{ marginTop: 14 }}>{err}</p>}
      {res && <div className={`result ${TONE[res.verdict] || "warn"}`} role="status">
        <b style={{ fontSize: 18 }}>{HEAD[res.verdict] || res.verdict}</b>
        <p style={{ margin: "6px 0 0" }}>{res.message}</p>
        {res.product && <p className="small muted" style={{ margin: "8px 0 0" }}>{res.product}{res.expires_at ? ` · best before ${date(res.expires_at)}` : ""} · {res.brand}</p>}
        {TONE[res.verdict] === "bad" && <p className="small" style={{ margin: "10px 0 0" }}>Don't use the product. {res.reported ? "We've told the manufacturer's brand-protection team." : ""} Keep the pack and the receipt if you can.</p>}
      </div>}
      <p className="small muted" style={{ marginTop: 30 }}>We don't store your IP address, device or name with a check.</p>
    </div>
  );
}
