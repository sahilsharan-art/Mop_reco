// React side of the "keep the page as the user left it" store (uiStateStore.ts holds the state). A screen replaces
// useState(initial) by useUiState("<screen>.<field>", initial) and its choice survives leaving the screen and a browser refresh.
import { useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from "react";
import { uiStore, clearUiState } from "./uiStateStore";

export { clearUiState };

/** Same shape as useState. The value is JSON in the store, so it must be JSON-serialisable. The snapshot read during server rendering is `initial`. */
export function useUiState<T>(key: string, initial: T): [T, (v: T | ((prev: T) => T)) => void] {
  // `initial` is often a fresh literal ([] / {}) on every render; the snapshot must keep one identity or React loops
  const stableInitial = useMemo(() => initial, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  const subscribe = useCallback((fn: () => void) => uiStore.subscribe(key, fn), [key]);
  const value = useSyncExternalStore(
    subscribe,
    () => uiStore.get<T>(key, stableInitial),
    () => stableInitial,
  );
  const set = useCallback(
    (v: T | ((prev: T) => T)) => {
      const next = typeof v === "function" ? (v as (prev: T) => T)(uiStore.get<T>(key, stableInitial)) : v;
      uiStore.set(key, next);
    },
    [key, stableInitial],
  );
  return [value, set];
}

// ---- sets (open dates, open sections): stored as an array of ids ----
export function toggleId(ids: readonly string[], id: string): string[] {
  return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
}
export function addIds(ids: readonly string[], more: readonly string[]): string[] {
  const seen = new Set(ids);
  const out = [...ids];
  for (const m of more) if (!seen.has(m)) (seen.add(m), out.push(m));
  return out;
}

export interface UiSetActions {
  toggle(id: string): void;
  has(id: string): boolean;
  add(ids: string[]): void;
  clear(): void;
}
const NONE: string[] = [];
export function useUiSet(key: string): [Set<string>, UiSetActions] {
  const [ids, setIds] = useUiState<string[]>(key, NONE);
  const set = useMemo(() => new Set(ids), [ids]);
  const actions = useMemo<UiSetActions>(
    () => ({
      toggle: (id) => setIds((prev) => toggleId(prev, id)),
      has: (id) => set.has(id),
      add: (more) => setIds((prev) => addIds(prev, more)),
      clear: () => setIds([]),
    }),
    [setIds, set],
  );
  return [set, actions];
}

// ---- reset only on a CHANGE ----
/** True when `next` differs from a value seen before. Nothing seen yet (null) is never a change: a restored page must not be wiped on mount. */
export function changedSince(prev: string | null, next: string): boolean {
  return prev !== null && prev !== next;
}

/**
 * Runs `reset` when `value` changes after it was first seen - never on mount. With `seenKey` the last seen value is itself remembered in the store,
 * so a value that changed while the screen was away (another screen's filter) still resets the screen when it is opened again.
 */
export function useResetOnChange(value: string, reset: () => void, seenKey?: string): void {
  const last = useRef<string | null>(null);
  useEffect(() => {
    const prev = seenKey ? uiStore.get<string | null>(seenKey, null) : last.current;
    if (changedSince(prev, value)) reset();
    if (seenKey) uiStore.set(seenKey, value);
    else last.current = value;
  }, [value]); // eslint-disable-line react-hooks/exhaustive-deps
}

// ---- scroll position ----
/** The position to scroll to once the page is tall enough to reach it; null while it is not. Nothing saved (<= 0) is the top. */
export function scrollTarget(saved: number, scrollHeight: number, innerHeight: number): number | null {
  if (!(saved > 0)) return 0;
  return scrollHeight - innerHeight >= saved ? saved : null;
}

export const SCROLL_RESTORE_MS = 1500;

/** Remembers window scroll per route key (saved as the person scrolls) and puts it back when the route is opened again, once its content is tall enough. */
export function useScrollMemory(routeKey: string): void {
  useEffect(() => {
    if (typeof window === "undefined") return;
    const key = `scroll.${routeKey}`;
    const saved = uiStore.get<number>(key, 0);
    let cancelled = false;
    let raf = 0;
    const started = Date.now();
    const stop = () => {
      cancelled = true;
      if (raf) cancelAnimationFrame(raf);
    };
    const step = () => {
      if (cancelled) return;
      const target = scrollTarget(saved, document.documentElement.scrollHeight, window.innerHeight);
      if (target !== null) {
        window.scrollTo(0, target);
        return;
      }
      if (Date.now() - started >= SCROLL_RESTORE_MS) return;
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    // the person took over: do not fight them
    const interrupt = () => stop();
    window.addEventListener("wheel", interrupt, { passive: true });
    window.addEventListener("touchstart", interrupt, { passive: true });
    window.addEventListener("keydown", interrupt);
    let pending = 0;
    const onScroll = () => {
      if (pending) return;
      pending = requestAnimationFrame(() => {
        pending = 0;
        uiStore.set(key, Math.round(window.scrollY));
      });
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      stop();
      if (pending) cancelAnimationFrame(pending);
      window.removeEventListener("wheel", interrupt);
      window.removeEventListener("touchstart", interrupt);
      window.removeEventListener("keydown", interrupt);
      window.removeEventListener("scroll", onScroll);
    };
  }, [routeKey]);
}
