import { useCallback, useEffect, useState } from "preact/hooks";
import { SourceError } from "./types";

export interface Loaded<T> {
  data: T | null;
  error: string | null;
  reload: () => void;
}

/** Loads data for a key. A reply for an earlier key is dropped, never shown under the new one. */
export function useLoad<T>(key: string | null, load: () => Promise<T>): Loaded<T> {
  const [state, setState] = useState<{ key: string | null; data: T | null; error: string | null }>({
    key: null,
    data: null,
    error: null,
  });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (key === null) return;
    let current = true;
    load().then(
      (data) => current && setState({ key, data, error: null }),
      (error: unknown) =>
        current &&
        setState({ key, data: null, error: error instanceof SourceError ? error.code : "unexpected" }),
    );
    return () => {
      current = false;
    };
  }, [key, version]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const fresh = state.key === key;
  return { data: fresh ? state.data : null, error: fresh ? state.error : null, reload };
}

export const VIEWS = ["workspace", "architecture", "observability", "governance"] as const;
export type View = (typeof VIEWS)[number];

export interface Route {
  view: View;
  requestId: string | null;
  threadId: string | null;
  spanId: string | null;
}

/** Hash routes work on any static host. The ID is a lookup key and grants nothing. */
export function parse(hash: string): Route {
  const [path = "", query = ""] = hash.replace(/^#\/?/, "").split("?");
  const [kind, id, view] = path.split("/").map(decodeURIComponent);
  const requestId = kind === "investigations" && id ? id : null;
  return {
    view: requestId ? (VIEWS.find((v) => v === view) ?? "workspace") : "workspace",
    requestId,
    threadId: kind === "threads" && id ? id : null,
    spanId: new URLSearchParams(query).get("span"),
  };
}

export const toThread = (id: string) => `#/threads/${encodeURIComponent(id)}`;
export const toView = (id: string, view: View = "workspace", spanId?: string) =>
  `#/investigations/${encodeURIComponent(id)}${view === "workspace" ? "" : `/${view}`}${spanId ? `?span=${spanId}` : ""}`;

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parse(location.hash));
  useEffect(() => {
    const update = () => setRoute(parse(location.hash));
    addEventListener("hashchange", update);
    update(); // The hash may have changed between the first render and this effect.
    return () => removeEventListener("hashchange", update);
  }, []);
  return route;
}

export function useMedia(query: string): boolean {
  const [matches, setMatches] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const list = matchMedia(query);
    const update = () => setMatches(list.matches);
    list.addEventListener("change", update);
    return () => list.removeEventListener("change", update);
  }, [query]);
  return matches;
}
