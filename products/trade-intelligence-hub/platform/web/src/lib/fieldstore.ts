// Offline-first store for the field app: IndexedDB + a last-writer-wins CRDT with hybrid logical clocks (the server uses the
// same rules). Every edit is a field-level operation stamped "<ms>:<counter>:<device>"; the outbox is pushed when there's signal.
import { api } from "./api";

export type Op = { collection: string; id: string; field?: string; value?: unknown; delete?: boolean; hlc: string };
export type Doc = { collection: string; id: string; fields: Record<string, { v: unknown; hlc: string }>; deleted_hlc: string };

const DB = "tih-field";
let dbp: Promise<IDBDatabase> | null = null;
function db(): Promise<IDBDatabase> {
  if (!dbp)
    dbp = new Promise((res, rej) => {
      const r = indexedDB.open(DB, 1);
      r.onupgradeneeded = () => {
        r.result.createObjectStore("docs", { keyPath: "key" });
        r.result.createObjectStore("outbox", { keyPath: "seq", autoIncrement: true });
        r.result.createObjectStore("meta");
      };
      r.onsuccess = () => res(r.result);
      r.onerror = () => rej(r.error);
    });
  return dbp;
}
function tx<T>(store: string, mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T> | void): Promise<T> {
  return db().then((d) => new Promise<T>((res, rej) => {
    const t = d.transaction(store, mode);
    const req = fn(t.objectStore(store));
    t.oncomplete = () => res(req ? (req as IDBRequest<T>).result : (undefined as T));
    t.onerror = () => rej(t.error);
  }));
}
const all = <T,>(store: string) => tx<T[]>(store, "readonly", (s) => s.getAll() as IDBRequest<T[]>);
export const meta = {
  get: (k: string) => tx<any>("meta", "readonly", (s) => s.get(k)),
  set: (k: string, v: unknown) => tx("meta", "readwrite", (s) => s.put(v, k)),
};

// ------------------------------------------------------------------ hybrid logical clock
let last = { ms: 0, c: 0 };
export async function deviceId(): Promise<string> {
  let d = await meta.get("device");
  if (!d) {
    d = "dev-" + crypto.getRandomValues(new Uint32Array(2)).join("").slice(0, 12);
    await meta.set("device", d);
  }
  return d;
}
async function tick(): Promise<string> {
  const node = await deviceId();
  const now = Date.now();
  if (now > last.ms) last = { ms: now, c: 0 };
  else last.c += 1;
  return `${String(last.ms).padStart(13, "0")}:${String(last.c).padStart(4, "0")}:${node}`;
}
function observe(remote: string) {
  const [ms, c] = remote.split(":");
  const m = +ms, cc = +c;
  if (m > last.ms || (m === last.ms && cc > last.c)) last = { ms: m, c: cc };
}

// ------------------------------------------------------------------ local writes
async function getDoc(collection: string, id: string): Promise<Doc> {
  const d = await tx<any>("docs", "readonly", (s) => s.get(`${collection}/${id}`));
  return d || { collection, id, fields: {}, deleted_hlc: "" };
}
async function putDoc(d: Doc) {
  await tx("docs", "readwrite", (s) => s.put({ ...d, key: `${d.collection}/${d.id}` }));
}
export async function setFields(collection: string, id: string, values: Record<string, unknown>) {
  const d = await getDoc(collection, id);
  for (const [field, value] of Object.entries(values)) {
    const hlc = await tick();
    d.fields[field] = { v: value, hlc };
    await tx("outbox", "readwrite", (s) => s.add({ collection, id, field, value, hlc }));
  }
  await putDoc(d);
}
export async function remove(collection: string, id: string) {
  const d = await getDoc(collection, id);
  const hlc = await tick();
  d.deleted_hlc = hlc;
  await putDoc(d);
  await tx("outbox", "readwrite", (s) => s.add({ collection, id, delete: true, hlc }));
}
export const pendingCount = () => tx<number>("outbox", "readonly", (s) => s.count());
export async function pendingDocIds(): Promise<Set<string>> {
  return new Set((await all<Op>("outbox")).map((o) => o.id));
}
export function materialize(d: Doc) {
  const maxField = Object.values(d.fields).reduce((a, f) => (f.hlc > a ? f.hlc : a), "");
  if (d.deleted_hlc && d.deleted_hlc >= maxField) return null;
  return Object.fromEntries(Object.entries(d.fields).map(([k, f]) => [k, f.v]));
}
export async function docs(collection: string) {
  const ds = (await all<Doc & { key: string }>("docs")).filter((d) => d.collection === collection);
  return (ds.map((d) => ({ id: d.id, data: materialize(d) })).filter((x) => x.data) as { id: string; data: Record<string, any> }[])
    .sort((a, b) => String(b.data.captured_at || "").localeCompare(String(a.data.captured_at || "")));
}

// ------------------------------------------------------------------ sync
type SyncResult = { pushed: number; pulled: number; superseded: number; rejected: number; flagged: number };
let inflight: Promise<SyncResult> | null = null;
/** One sync at a time: a reconnect, the timer and a tap on Send all share the same run. */
export function sync(): Promise<SyncResult> {
  if (!inflight) inflight = doSync().finally(() => { inflight = null; });
  return inflight;
}
async function doSync(): Promise<SyncResult> {
  const dev = await deviceId();
  const outbox = await all<Op & { seq: number }>("outbox");
  let pushed = 0, superseded = 0, rejected = 0;
  for (let i = 0; i < outbox.length; i += 500) {
    const batch = outbox.slice(i, i + 500);
    const r = await api.post("/api/c/field/sync/push", { device_id: dev, ops: batch.map(({ seq, ...o }) => o) });
    pushed += r.applied;
    superseded += r.superseded;
    rejected += r.rejected;
    await tx("outbox", "readwrite", (s) => { batch.forEach((b) => s.delete(b.seq)); });
  }
  let since = (await meta.get("since")) || "";
  let pulled = 0, flagged = 0;
  const status: Record<string, any> = (await meta.get("status")) || {};
  for (;;) {
    const r = await api.get(`/api/c/field/sync/pull?device_id=${dev}&since=${encodeURIComponent(since)}`);
    for (const remote of r.docs as Doc[]) {
      const local = await getDoc(remote.collection, remote.id);
      for (const [k, f] of Object.entries(remote.fields)) {
        observe(f.hlc);
        if (!local.fields[k] || f.hlc > local.fields[k].hlc) local.fields[k] = f;   // LWW merge, same rule as the server
      }
      if (remote.deleted_hlc > (local.deleted_hlc || "")) local.deleted_hlc = remote.deleted_hlc;
      await putDoc(local);
      pulled++;
    }
    for (const [k, v] of Object.entries(r.status || {})) {
      status[k] = v;
      if ((v as any).status === "flagged") flagged++;
    }
    since = r.server_clock;
    await meta.set("since", since);
    if (!r.more) break;
  }
  await meta.set("status", status);
  await meta.set("last_sync", new Date().toISOString());
  return { pushed, pulled, superseded, rejected, flagged };
}
export const lastSync = () => meta.get("last_sync");
export const serverStatus = async (): Promise<Record<string, any>> => (await meta.get("status")) || {};

export async function hashFile(f: File): Promise<string> {
  const buf = await crypto.subtle.digest("SHA-256", await f.arrayBuffer());
  return Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("");
}
