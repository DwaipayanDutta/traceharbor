/// <reference types="vitest" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Production build is written straight into the Python package so the wheel bundles it.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/tracenest/web/dist", emptyOutDir: true, chunkSizeWarningLimit: 900 },
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:7331", "/health": "http://127.0.0.1:7331" } },
  test: { environment: "jsdom", globals: true, setupFiles: ["./src/test/setup.ts"], css: false },
});
