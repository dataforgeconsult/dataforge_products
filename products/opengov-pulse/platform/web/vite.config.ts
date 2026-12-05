import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` proxies API calls to a local API (OGP_API, default http://127.0.0.1:8091)
const api = process.env.OGP_API || "http://127.0.0.1:8091";
export default defineConfig({
  plugins: [react()],
  server: { port: 5175, proxy: { "/api": api, "/health": api, "/ready": api, "/metrics": api } },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 900 },
});
