import { defineConfig } from "vite";

export default defineConfig({
  // Relative paths let the replay work from any folder, including a repository subpath.
  base: "./",
  server: { fs: { allow: [".."] } },
  build: { emptyOutDir: true, assetsInlineLimit: 0 },
});
