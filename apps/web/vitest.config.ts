import path from "node:path";
import { defineConfig } from "vitest/config";
import tsconfigPaths from "vite-tsconfig-paths";

// Unit tests for the fork's web code (squadron); the app build uses vite.config.ts.
export default defineConfig({
  plugins: [tsconfigPaths()],
  resolve: {
    alias: {
      // same Next.js shims as vite.config.ts, for tests that render upstream components
      "next/link": path.resolve(__dirname, "app/compat/next/link.tsx"),
      "next/navigation": path.resolve(__dirname, "app/compat/next/navigation.ts"),
      "next/script": path.resolve(__dirname, "app/compat/next/script.tsx"),
    },
  },
  test: {
    environment: "jsdom",
    include: ["core/**/*.test.{ts,tsx}"],
  },
});
