import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The API serves the built dashboard from the same origin (D-016); in dev, Vite proxies /api.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": process.env.OPENTRACE_API_URL ?? "http://127.0.0.1:8000" },
  },
  build: { sourcemap: true },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
