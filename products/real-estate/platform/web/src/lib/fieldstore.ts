// Offline-first store for the field app: IndexedDB + LWW-map CRDT with hybrid logical clocks (same rules as the server).
import { api } from "./api";

export type Op = { collection: string; id: string; field?: string; value?: unknown; delete?: boolean; hlc: string };
export type Doc = { collection: string; id: string; fields: Record<string, { v: unknown; hlc: string }>; deleted_hlc: string };

const DB = "dfre-field";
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
const meta = {
  get: (k: string) => tx<any>("meta", "readonly", (s) => s.get(k)),
  set: (k: string, v: unknown) => tx("meta", "readwrite", (s) => s.put(v, k)),
};

// ------------------------------------------------------------------ hybrid logical clock
let last = { ms: 0, c: 0 };
export async function deviceId(): Promise<string> {
  let d = await meta.get("device");
  if (!d) {
    d = "dev-" + Math.random().toString(36).slice(2, 10);
    await meta.set("device", d);
  }
  return d;
}
export async function tick(): Promise<string> {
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
export async function docs(collection: string) {
  const ds = (await all<Doc & { key: string }>("docs")).filter((d) => d.collection === collection);
  return ds.map((d) => ({ id: d.id, data: materialize(d) })).filter((x) => x.data) as { id: string; data: Record<string, any> }[];
}
export function materialize(d: Doc) {
  const maxField = Object.values(d.fields).reduce((a, f) => (f.hlc > a ? f.hlc : a), "");
  if (d.deleted_hlc && d.deleted_hlc >= maxField) return null;
  return Object.fromEntries(Object.entries(d.fields).map(([k, f]) => [k, f.v]));
}

// ------------------------------------------------------------------ sync
export async function sync(): Promise<{ pushed: number; pulled: number; superseded: number }> {
  const dev = await deviceId();
  const outbox = await all<Op & { seq: number }>("outbox");
  let pushed = 0, superseded = 0;
  for (let i = 0; i < outbox.length; i += 500) {
    const batch = outbox.slice(i, i + 500);
    const r = await api.post("/api/m/sync/push", { device_id: dev, ops: batch.map(({ seq, ...o }) => o) });
    pushed += r.applied;
    superseded += r.superseded;
    await tx("outbox", "readwrite", (s) => { batch.forEach((b) => s.delete(b.seq)); });
  }
  let since = (await meta.get("since")) || "";
  let pulled = 0;
  for (;;) {
    const r = await api.get(`/api/m/sync/pull?device_id=${dev}&since=${encodeURIComponent(since)}`);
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
    since = r.server_clock;
    await meta.set("since", since);
    if (!r.more) break;
  }
  await meta.set("last_sync", new Date().toISOString());
  return { pushed, pulled, superseded };
}
export const lastSync = () => meta.get("last_sync");
