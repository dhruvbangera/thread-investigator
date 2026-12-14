import type { Source } from "./types";

// Resolved at build time, so the replay bundle contains no API client and the app no saved runs.
export const source: Source =
  import.meta.env.VITE_SOURCE === "replay"
    ? (await import("./replay")).source
    : (await import("./api")).source;
