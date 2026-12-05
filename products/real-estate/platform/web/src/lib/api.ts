// Thin client for the DataForge Real Estate API. Cookie session + double-submit CSRF header.

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function csrf(): string {
  const m = document.cookie.match(/(?:^|; )dfre_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

async function req<T>(method: string, path: string, body?: unknown, form?: FormData): Promise<T> {
  const headers: Record<string, string> = { "x-csrf-token": csrf() };
  let payload: BodyInit | undefined;
  if (form) payload = form;
  else if (body !== undefined) {
    headers["content-type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const r = await fetch(path, { method, headers, body: payload, credentials: "same-origin" });
  const ct = r.headers.get("content-type") || "";
  if (!r.ok) {
    let msg = r.statusText;
    if (ct.includes("json")) {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : Array.isArray(j.detail) ? j.detail.map((d: any) => `${(d.loc || []).slice(-1)[0]}: ${d.msg}`).join("; ") : msg;
    }
    throw new ApiError(r.status, msg);
  }
  if (ct.includes("json")) return r.json();
  return (await r.text()) as unknown as T;
}

export const api = {
  get: <T = any>(p: string) => req<T>("GET", p),
  post: <T = any>(p: string, b?: unknown) => req<T>("POST", p, b ?? {}),
  put: <T = any>(p: string, b?: unknown) => req<T>("PUT", p, b ?? {}),
  patch: <T = any>(p: string, b?: unknown) => req<T>("PATCH", p, b ?? {}),
  del: <T = any>(p: string) => req<T>("DELETE", p),
  form: <T = any>(p: string, f: FormData) => req<T>("POST", p, undefined, f),
  download: async (p: string, f?: FormData, name = "download.csv") => {
    const r = await fetch(p, { method: f ? "POST" : "GET", body: f, headers: { "x-csrf-token": csrf() }, credentials: "same-origin" });
    if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({ detail: r.statusText }))).detail);
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    URL.revokeObjectURL(a.href);
  },
};

export type Module = { id: string; name: string; short: string; problem: string; summary: string; outcomes: string[]; stack: string[]; markets: string };
export type Plan = {
  id: string; name: string; tagline: string; self_serve: boolean; module_slots: number; module_choices: string[]; seats: number | null;
  regions: number | null; api_calls_month: number | null; records: number | null; features: string[]; price: { month: number; year: number } | null;
  currency: string; sso: boolean; sla: string | null; support: string;
};
export type Catalog = { modules: Module[]; plans: Plan[]; roles: Record<string, string>; product: string; company: string; support_email: string; trial_days: number; billing_provider: string };
export type Org = { id: string; name: string; slug: string; plan: string; status: string; modules: string[]; trial_ends_at: string | null; settings: Record<string, any>; currency: string; country: string; region: string };
export type Me = {
  user: { id: string; email: string; name: string; email_verified: boolean; mfa_enabled: boolean; is_superadmin: boolean } | null;
  org: Org | null; role: string; orgs: { id: string; name: string; plan: string; status: string; role: string }[];
};

export const money = (v: number | null | undefined, cur = "NGN", minor = false) => {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  const n = minor ? v / 100 : v;
  const abs = Math.abs(n);
  const sym = cur === "USD" ? "$" : "₦";
  if (abs >= 1e9) return `${sym}${(n / 1e9).toFixed(abs >= 1e10 ? 1 : 2)}bn`;
  if (abs >= 1e6) return `${sym}${(n / 1e6).toFixed(abs >= 1e7 ? 1 : 2)}m`;
  return `${sym}${Math.round(n).toLocaleString()}`;
};
export const fullMoney = (v: number, cur = "NGN", minor = false) => `${cur === "USD" ? "$" : "₦"}${Math.round(minor ? v / 100 : v).toLocaleString()}`;
export const num = (v: number | null | undefined, d = 0) => (v === null || v === undefined ? "–" : v.toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }));
export const pct = (v: number | null | undefined, d = 1) => (v === null || v === undefined ? "–" : `${(v * 100).toFixed(d)}%`);
export const ago = (iso: string | null | undefined) => {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 0) {
    const f = -s;
    if (f < 3600) return `in ${Math.round(f / 60)} min`;
    if (f < 86400) return `in ${Math.round(f / 3600)} h`;
    return `in ${Math.round(f / 86400)} days`;
  }
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
};
export const date = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "–");
