import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` proxies API calls to a local API (DFRE_API, default http://127.0.0.1:8090)
const api = process.env.DFRE_API || "http://127.0.0.1:8090";
export default defineConfig({
  plugins: [react()],
  server: { port: 5174, proxy: { "/api": api, "/health": api, "/ready": api, "/metrics": api } },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 900 },
});
