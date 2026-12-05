import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, Catalog, Me } from "./api";

type Session = { me: Me | null; catalog: Catalog | null; refresh: () => Promise<void>; loading: boolean };
const Ctx = createContext<Session>({ me: null, catalog: null, refresh: async () => {}, loading: true });

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [loading, setLoading] = useState(true);
  const refresh = useCallback(async () => {
    try {
      setMe(await api.get<Me>("/api/auth/me"));
    } catch {
      setMe({ user: null, org: null, role: "", orgs: [] });
    }
  }, []);
  useEffect(() => {
    Promise.all([refresh(), api.get<Catalog>("/api/public/catalog").then(setCatalog).catch(() => {})]).finally(() => setLoading(false));
  }, [refresh]);
  return <Ctx.Provider value={{ me, catalog, refresh, loading }}>{children}</Ctx.Provider>;
}

export const useSession = () => useContext(Ctx);

export function useCatalogFor(currency: string) {
  const [cat, setCat] = useState<Catalog | null>(null);
  useEffect(() => { api.get<Catalog>(`/api/public/catalog?currency=${currency}`).then(setCat).catch(() => {}); }, [currency]);
  return cat;
}

export const can = (role: string, min: "viewer" | "analyst" | "admin" | "owner") =>
  ({ viewer: 1, investigator: 2, analyst: 2, admin: 3, owner: 4 } as Record<string, number>)[role] >= ({ viewer: 1, analyst: 2, admin: 3, owner: 4 })[min];
