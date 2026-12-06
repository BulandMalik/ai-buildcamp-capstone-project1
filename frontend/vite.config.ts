/// <reference types="vitest/config" />
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// frontend/.env: VITE_* values go into the bundle (public); DEV_API_PROXY_TARGET is
// read here only, for the dev server proxy.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, new URL(".", import.meta.url).pathname, "");
  return {
    // React support: JSX transform and fast refresh (keeps state while you edit).
    plugins: [react()],
    // Dev only: the browser calls /api on the Vite server, which forwards to FastAPI.
    // This avoids CORS. In Docker, nginx (frontend/nginx.conf) does this job instead.
    server: { proxy: { "/api": env.DEV_API_PROXY_TARGET || "http://localhost:8000" } },
    // Vitest, the test runner, runs tests in a simulated browser DOM (jsdom), not a real browser.
    test: { environment: "jsdom", setupFiles: ["./src/test-setup.ts"] },
  };
});
