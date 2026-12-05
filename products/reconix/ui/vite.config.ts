import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` proxies API calls to a local Reconix API (RECONIX_API, default http://127.0.0.1:8080)
const api = process.env.RECONIX_API || "http://127.0.0.1:8080";
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": api, "/health": api, "/ready": api, "/docs": api, "/openapi.json": api } },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 900 },
});
