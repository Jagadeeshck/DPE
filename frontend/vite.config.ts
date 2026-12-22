import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({
  plugins: [react()],
  server: { fs: { allow: [".."] } },
  test: {
    environment: "jsdom",
    css: { include: [/design\.css/] },
    globals: true,
    setupFiles: "./src/test/setup.ts",
    env: { VITE_DPE_USE_MOCK: "true" }
  }
});
