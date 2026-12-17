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
      // the ES build, as the app takes; the CommonJS one would load a second ProseMirror
      "prosemirror-codemark": path.resolve(
        __dirname,
        "../../packages/editor/node_modules/prosemirror-codemark/dist/esm/index.js"
      ),
    },
  },
  test: {
    environment: "jsdom",
    include: ["core/**/*.test.{ts,tsx}"],
    server: { deps: { inline: [/prosemirror-codemark/] } },
  },
});
