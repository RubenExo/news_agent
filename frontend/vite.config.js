import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The Python API (python -m pipeline.api) serves the data. API_URL points
    // at another copy, e.g. API_URL=http://127.0.0.1:8001 for a test API.
    proxy: { "/api": process.env.API_URL ?? "http://127.0.0.1:8000" },
  },
});
