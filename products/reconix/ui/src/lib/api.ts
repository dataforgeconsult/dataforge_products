// Typed-enough client for every Reconix endpoint. API key + user are kept in localStorage.
export type Json = any;

const KEY = "reconix.apiKey";
const USER = "reconix.user";
export const auth = {
  get key() { return localStorage.getItem(KEY) || ""; },
  get user() { return localStorage.getItem(USER) || ""; },
  set(key: string, user: string) { localStorage.setItem(KEY, key); localStorage.setItem(USER, user); },
  clear() { localStorage.removeItem(KEY); },
};

export class ApiError extends Error {
  status: number;
  detail: any;
  constructor(status: number, detail: any) {
    super(typeof detail === "string" ? detail : detail?.message || JSON.stringify(detail));
    this.status = status;
    this.detail = detail;
  }
}

async function req<T = Json>(method: string, path: string, body?: any, opts: { raw?: boolean; text?: string; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (auth.key) headers["X-API-Key"] = auth.key;
  if (auth.user) headers["X-User"] = auth.user;
  let payload: BodyInit | undefined;
  if (opts.form) payload = opts.form;
  else if (opts.text !== undefined) { headers["Content-Type"] = "text/yaml"; payload = opts.text; }
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const r = await fetch(path, { method, headers, body: payload });
  if (r.status === 204) return undefined as T;
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) {
    if (r.status === 401) window.dispatchEvent(new Event("reconix:unauthorized"));
    throw new ApiError(r.status, (data as any)?.detail ?? data);
  }
  return data as T;
}

const q = (o: Record<string, any>) => {
  const s = new URLSearchParams();
  Object.entries(o).forEach(([k, v]) => v !== undefined && v !== null && v !== "" && s.set(k, String(v)));
  const t = s.toString();
  return t ? `?${t}` : "";
};

export const api = {
  // ops
  uiConfig: () => req("GET", "/api/v1/ui/config"),
  license: () => req("GET", "/api/v1/license"),
  health: () => req("GET", "/health"),
  ready: () => req("GET", "/ready"),
  // recons
  schema: () => req("GET", "/api/v1/recons/schema"),
  recons: (p: { active_only?: boolean; tag?: string } = {}) => req<Json[]>("GET", `/api/v1/recons${q(p)}`),
  recon: (id: string, version?: number) => req("GET", `/api/v1/recons/${id}${q({ version })}`),
  reconYaml: (id: string, version?: number) => req("GET", `/api/v1/recons/${id}${q({ version, fmt: "yaml" })}`),
  validate: (config: Json) => req("POST", "/api/v1/recons/validate", config),
  createRecon: (config: Json, comment?: string) => req("POST", `/api/v1/recons${q({ comment })}`, config),
  updateRecon: (id: string, config: Json, comment?: string) => req("PUT", `/api/v1/recons/${id}${q({ comment })}`, config),
  versions: (id: string) => req<Json[]>("GET", `/api/v1/recons/${id}/versions`),
  enableRecon: (id: string) => req("POST", `/api/v1/recons/${id}/enable`),
  disableRecon: (id: string) => req("POST", `/api/v1/recons/${id}/disable`),
  previewRecon: (id: string, params: Json) => req("POST", `/api/v1/recons/${id}/preview`, params),
  reconAlerts: (id: string, unacked_only = false) => req<Json[]>("GET", `/api/v1/recons/${id}/alerts${q({ unacked_only })}`),
  // runs
  trigger: (id: string, params: Json, version?: number) => req("POST", `/api/v1/recons/${id}/runs`, { params, version }),
  runs: (p: { recon_id?: string; status?: string; limit?: number; offset?: number } = {}) => req<Json[]>("GET", `/api/v1/runs${q(p)}`),
  run: (rid: string) => req("GET", `/api/v1/runs/${rid}`),
  runMetrics: (rid: string) => req("GET", `/api/v1/runs/${rid}/metrics`),
  runAlerts: (rid: string) => req<Json[]>("GET", `/api/v1/runs/${rid}/alerts`),
  runEvents: (rid: string, after_id = 0) => req<Json[]>("GET", `/api/v1/runs/${rid}/events${q({ after_id })}`),
  eventStreamUrl: (rid: string) => `/api/v1/runs/${rid}/events/stream${q({ api_key: auth.key })}`,
  resume: (rid: string, from_stage?: string) => req("POST", `/api/v1/runs/${rid}/resume`, { from_stage: from_stage || null }),
  cancel: (rid: string) => req("POST", `/api/v1/runs/${rid}/cancel`),
  alerts: (p: { recon_id?: string; unacked_only?: boolean; limit?: number } = {}) => req<Json[]>("GET", `/api/v1/alerts${q(p)}`),
  reconAlertsAll: () => req<Json[]>("GET", `/api/v1/alerts${q({ unacked_only: true, limit: 200 })}`),
  ackAlert: (id: number) => req("POST", `/api/v1/alerts/${id}/ack`),
  // schedules
  schedules: (p: { recon_id?: string; enabled?: boolean } = {}) => req<Json[]>("GET", `/api/v1/schedules${q(p)}`),
  createSchedule: (reconId: string, body: Json) => req("POST", `/api/v1/recons/${reconId}/schedules`, body),
  updateSchedule: (sid: string, body: Json) => req("PUT", `/api/v1/schedules/${sid}`, body),
  deleteSchedule: (sid: string) => req("DELETE", `/api/v1/schedules/${sid}`),
  enableSchedule: (sid: string) => req("POST", `/api/v1/schedules/${sid}/enable`),
  disableSchedule: (sid: string) => req("POST", `/api/v1/schedules/${sid}/disable`),
  scheduleNext: (sid: string, n = 5) => req<Json[]>("GET", `/api/v1/schedules/${sid}/next${q({ n })}`),
  triggerSchedule: (sid: string) => req("POST", `/api/v1/schedules/${sid}/trigger`),
  cronValidate: (cron: string, timezone: string, n = 5) => req("POST", `/api/v1/tools/cron/validate${q({ cron, timezone, n })}`),
  // connections
  catalog: () => req("GET", "/api/v1/connectors/catalog"),
  connections: (type?: string) => req<Json[]>("GET", `/api/v1/connections${q({ type })}`),
  connection: (name: string) => req("GET", `/api/v1/connections/${name}`),
  createConnection: (body: Json) => req("POST", "/api/v1/connections", body),
  updateConnection: (name: string, body: Json) => req("PUT", `/api/v1/connections/${name}`, body),
  deleteConnection: (name: string) => req("DELETE", `/api/v1/connections/${name}`),
  testInline: (spec: Json) => req("POST", "/api/v1/connections/test", spec),
  testSaved: (name: string) => req("POST", `/api/v1/connections/${name}/test`),
  discover: (name: string, action: string, ref: Json = {}, limit = 20) =>
    req("POST", `/api/v1/connections/${name}/discover`, { action, ref, limit }),
  discoverInline: (connection: Json, action: string, ref: Json = {}, limit = 20) =>
    req("POST", "/api/v1/connections/discover", { connection, action, ref, limit }),
  datasetColumns: (config: Json, dataset: string, params: Json = {}) =>
    req("POST", "/api/v1/discovery/dataset-columns", { config, dataset, params }),
  draftContext: (config: Json, params: Json = {}) => req("POST", "/api/v1/discovery/context", { config, params }),
  // tools
  render: (template: string, variables: Json = {}, context: Json = {}) => req("POST", "/api/v1/tools/render", { template, variables, context }),
  previewConfig: (config: string, params: Json = {}) => req("POST", "/api/v1/tools/preview", { config, params }),
  sshCheck: (hosts?: string, user?: string) => req("GET", `/api/v1/tools/ssh-check${q({ hosts, user })}`),
  // ai
  models: () => req("GET", "/api/v1/ai/models"),
  runReport: (rid: string) => req("GET", `/api/v1/ai/runs/${rid}/report`),
  createRunReport: (rid: string, model?: string) => req("POST", `/api/v1/ai/runs/${rid}/report${q({ model })}`),
  insights: (id: string, days = 30, narrative = true, model?: string) => req("GET", `/api/v1/ai/recons/${id}/insights${q({ days, narrative, model })}`),
  drafts: (status?: string) => req<Json[]>("GET", `/api/v1/ai/drafts${q({ status })}`),
  draft: (id: string, include_source = false) => req("GET", `/api/v1/ai/drafts/${id}${q({ include_source })}`),
  createDraft: (file: File, hint?: string, model?: string, recon_id?: string) => {
    const f = new FormData();
    f.append("file", file);
    if (hint) f.append("hint", hint);
    if (model) f.append("model", model);
    if (recon_id) f.append("recon_id", recon_id);
    return req("POST", "/api/v1/ai/drafts", undefined, { form: f });
  },
  uploadOptions: () => req("GET", "/api/v1/uploads/options"),
  upload: (file: File, fields: Record<string, any>) => {
    const f = new FormData();
    f.append("file", file);
    Object.entries(fields).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") f.append(k, typeof v === "object" ? JSON.stringify(v) : String(v)); });
    return req("POST", "/api/v1/uploads", undefined, { form: f });
  },
  previewStatement: (file: File, statement: Json) => {
    const f = new FormData();
    f.append("file", file);
    f.append("statement", JSON.stringify(statement || {}));
    return req("POST", "/api/v1/statements/preview", undefined, { form: f });
  },
  previewStoredStatement: (body: Json) => req("POST", "/api/v1/statements/preview-stored", body),
  fuzzyScore: (a: string, b: string) => req("POST", "/api/v1/fuzzy/score", { a, b }),
  editDraft: (id: string, config_yaml: string) => req("PUT", `/api/v1/ai/drafts/${id}`, { config_yaml }),
  approveDraft: (id: string, comment?: string) => req("POST", `/api/v1/ai/drafts/${id}/approve`, { comment }),
  rejectDraft: (id: string, comment?: string) => req("POST", `/api/v1/ai/drafts/${id}/reject`, { comment }),
};
