import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "tests",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? "github" : "list",
  projects: [
    { name: "replay", testMatch: "replay.spec.ts", use: { baseURL: "http://localhost:4174/demo/" } },
    { name: "app", testMatch: "app.spec.ts", use: { baseURL: "http://localhost:8010/" } },
  ],
  webServer: [
    // Served from a subpath, the way a repository page would host it.
    {
      command: "npx vite preview --outDir dist-replay --base /demo/ --host localhost --port 4174 --strictPort --bypass-lock",
      url: "http://localhost:4174/demo/",
    },
    {
      command: "uv run python -m devkit.dev_server",
      cwd: "..",
      env: { TI_PORT: "8010", TI_DB: ":memory:" },
      url: "http://localhost:8010/api/session",
    },
  ],
});
