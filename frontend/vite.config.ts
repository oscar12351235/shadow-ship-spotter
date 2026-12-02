import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The backend (`run.py serve`) listens on 127.0.0.1:8000; the dev server proxies /api to it.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8000" } },
  preview: { port: 4173, proxy: { "/api": "http://127.0.0.1:8000" } },
  test: { environment: "node" },
});
