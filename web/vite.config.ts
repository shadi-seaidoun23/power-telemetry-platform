import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The dashboard calls the API on the same origin under /v1. In dev, Vite forwards
// /v1 to the API (PTP_API_URL, default the port `make up` publishes); in Compose,
// nginx does the same (deploy/web.nginx.conf).
const apiUrl = process.env.PTP_API_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/v1": apiUrl } },
  // Recharts is most of the bundle; one chunk is fine for a local dashboard.
  build: { chunkSizeWarningLimit: 800 },
  test: { environment: "node" },
});
