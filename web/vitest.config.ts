import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import path from "node:path";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": path.resolve(__dirname, "src") },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
    // Python 테스트는 tests/ 에 있으므로 프론트 테스트는 src/ 에 co-locate 한다
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
