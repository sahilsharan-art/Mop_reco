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

/** A remembered choice is used only while it is still one of the allowed values; otherwise the fallback. */
export function pickAllowed<T>(value: T, allowed: readonly T[], fallback: T): T {
  return allowed.includes(value) ? value : fallback;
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

/** Where to stop when the page never became tall enough in time: as far down as the page goes, but not past the remembered position. */
export function scrollFallback(saved: number, scrollHeight: number, innerHeight: number): number {
  const max = Math.max(0, scrollHeight - innerHeight);
  return saved > 0 ? Math.min(saved, max) : 0;
}

/** How long a restore keeps waiting for the screen to be tall enough (a cold Summary takes about 5 s on the server; a cached one is instant). */
export const SCROLL_RESTORE_MS = 4000;
/** A burst of scrolling is saved once, this long after it stops (not one write per frame). */
export const SCROLL_SAVE_MS = 150;

/** The router's own loading (skeleton) view is on screen: the page is not the route's content yet, so its height says nothing about the saved position. */
function routePending(): boolean {
  return document.querySelector("main.page main.skeleton-page[role='status']") !== null;
}

/**
 * Remembers window scroll per route key and puts it back when the route is opened again. The router's own scroll handling is switched off (router.tsx),
 * so this is the only thing that moves the page. `ready` must be true only once the route's content has rendered: nothing is saved or restored before then.
 * A restore waits (up to SCROLL_RESTORE_MS) until the router's loading view is gone and the page is tall enough, scrolls once, and gives way at once if the
 * person scrolls, touches or presses a key. Scrolling is saved only after that, so a page that is still short (the browser clamps the position) can never
 * overwrite what was remembered.
 */
export function useScrollMemory(routeKey: string, ready = true): void {
  useEffect(() => {
    if (typeof window === "undefined" || !ready) return;
    const key = `scroll.${routeKey}`;
    const saved = uiStore.get<number>(key, 0);
    const started = Date.now();
    let raf = 0;
    let armed = false; // saving starts once the restore is over (done, expired or interrupted)
    let lastY = saved;
    let dirty = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const flush = () => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      if (dirty) {
        dirty = false;
        uiStore.set(key, lastY);
      }
    };
    const arm = () => {
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      armed = true;
    };
    const step = () => {
      raf = 0;
      if (armed) return;
      if (!routePending()) {
        const target = scrollTarget(saved, document.documentElement.scrollHeight, window.innerHeight);
        if (target !== null) {
          window.scrollTo(0, target);
          arm();
          return;
        }
      }
      if (Date.now() - started >= SCROLL_RESTORE_MS) {
        // out of time: go as far as the page reaches rather than stay wherever the previous route left the window
        if (!routePending()) window.scrollTo(0, scrollFallback(saved, document.documentElement.scrollHeight, window.innerHeight));
        return arm();
      }
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);

    const events = ["wheel", "touchstart", "keydown", "pointerdown"] as const;
    for (const e of events) window.addEventListener(e, arm, { passive: true });
    const onScroll = () => {
      if (!armed) return;
      lastY = Math.round(window.scrollY);
      dirty = true;
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(flush, SCROLL_SAVE_MS);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      for (const e of events) window.removeEventListener(e, arm);
      if (raf) cancelAnimationFrame(raf);
      flush(); // the last position seen while this route owned the key - never a value read now, after the page has changed
    };
  }, [routeKey, ready]);
}
