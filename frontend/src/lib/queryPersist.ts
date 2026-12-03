// Pure helpers for keeping the query cache in sessionStorage across a page refresh. No React, no imports from api.ts.
import type { DehydratedState } from "@tanstack/react-query";

export const PERSIST_KEY = "mop.rq.v1";
export const PERSIST_MAX_AGE_MS = 30 * 60_000;
export const PERSIST_MAX_BYTES = 2_000_000;
const FORMAT = 1;

/** Only screen figures and notices are persisted, and nothing larger than 2 MB per query (sessionStorage holds about 5 MB in all). */
export function shouldPersist(queryKey: readonly unknown[], bytes: number): boolean {
  const head = queryKey[0];
  return (head === "screen" || head === "notices") && bytes <= PERSIST_MAX_BYTES;
}

export function persistBuster(buildId: string, version: string | null): string {
  return `${buildId}|${version ?? ""}`;
}

export function serializeCache(dehydrated: DehydratedState, buildId: string, version: string | null, now: number): string | null {
  const queries = dehydrated.queries.filter((q) => {
    if (q.state.status !== "success") return false;
    let bytes: number;
    try {
      bytes = (JSON.stringify(q.state.data) ?? "").length;
    } catch {
      return false;
    }
    return shouldPersist(q.queryKey, bytes);
  });
  if (queries.length === 0) return null;
  let blob: string;
  try {
    blob = JSON.stringify({ v: FORMAT, savedAt: now, buster: buildId, version, state: { mutations: [], queries } });
  } catch {
    return null;
  }
  return blob.length > PERSIST_MAX_BYTES * 4 ? null : blob;
}

export function restoreCache(raw: string | null, buildId: string, now: number): { state: DehydratedState; version: string | null } | null {
  if (!raw) return null;
  try {
    const blob = JSON.parse(raw);
    if (!blob || typeof blob !== "object" || blob.v !== FORMAT) return null;
    if (blob.buster !== buildId) return null; // another build: response shapes may differ
    if (typeof blob.savedAt !== "number" || now - blob.savedAt > PERSIST_MAX_AGE_MS) return null;
    const state = blob.state;
    if (!state || !Array.isArray(state.queries)) return null;
    return { state: { mutations: [], queries: state.queries } as DehydratedState, version: typeof blob.version === "string" ? blob.version : null };
  } catch {
    return null;
  }
}

const clearListeners = new Set<() => void>();
/** Called whenever the persisted cache is cleared (sign-out, a 401): the writer stops and the in-memory cache is dropped. Returns an unsubscribe. */
export function onPersistedCacheCleared(fn: () => void): () => void {
  clearListeners.add(fn);
  return () => void clearListeners.delete(fn);
}

export function clearPersistedCache(storage?: Pick<Storage, "removeItem">): void {
  try {
    const s = storage ?? (typeof window !== "undefined" ? window.sessionStorage : undefined);
    s?.removeItem(PERSIST_KEY);
  } catch {
    /* storage unavailable: nothing was persisted */
  }
  if (!storage) {
    clearListeners.forEach((fn) => {
      try {
        fn();
      } catch {
        /* a listener must never break sign-out */
      }
    });
  }
}
