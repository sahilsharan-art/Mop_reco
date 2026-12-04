// Warm the query cache before a screen is opened: on intent (hover / focus / touch / click on a nav link) and, quietly, when the app is idle.
// Every query here is built from the shared path builders (lib/paths.ts) and the same option builders the screens use, so a prefetched
// entry has exactly the key the screen reads. prefetchQuery skips data still fresh under the client's staleTime and never throws.
import type { FetchQueryOptions, QueryClient } from "@tanstack/react-query";
import { apiQuery, noticesQuery, screenQuery, type Filter, type Summary, type TableData } from "./api";
import { cmsPath, exceptionBillsPath, floatPath, matchingPath, refundsPath, screenPath, summaryByDatePath, summaryTablesPath, taskStoresPath, taskTypesPath } from "./paths";

export type ScreenKey = "summary" | "tasks" | "cash" | "float" | "exceptions" | "cms" | "matching" | "refunds";

/** The order the screens appear in the navigation bar; the idle prefetch follows it. */
export const SCREEN_ORDER: readonly ScreenKey[] = ["summary", "tasks", "cash", "float", "exceptions", "matching", "refunds", "cms"];

const NAV_PATH: Record<string, ScreenKey> = {
  "/summary": "summary",
  "/tasks": "tasks",
  "/cash": "cash",
  "/float": "float",
  "/exceptions": "exceptions",
  "/cms": "cms",
  "/matching": "matching",
  "/refunds": "refunds",
};

/** The prefetch key of a navigation target; null for screens that are not prefetched (uploads, masters, runs, users: cheap or live). */
export function screenKeyForPath(to: string): ScreenKey | null {
  return NAV_PATH[to] ?? null;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type ScreenQuery = FetchQueryOptions<any, any, any, any>;

/** The queries a screen starts with when it is first opened (its default tab / view / page), all of which can run at once. Nothing behind a user action. */
export function screenQueries(screen: ScreenKey, filter: Filter): ScreenQuery[] {
  switch (screen) {
    case "summary":
      return [
        screenQuery(screenPath("summary", filter)),
        apiQuery<unknown>(summaryTablesPath(filter)),
        apiQuery<unknown>(summaryByDatePath(filter)),
        noticesQuery(filter),
      ];
    case "tasks":
      return [screenQuery(screenPath("tasks", filter)), apiQuery<unknown>(taskTypesPath(filter)), apiQuery<unknown>(taskStoresPath(filter))];
    case "cash":
      return [screenQuery(screenPath("cash", filter))];
    case "float":
      return [apiQuery<unknown>(floatPath(filter))];
    case "exceptions":
      return [apiQuery<unknown>(exceptionBillsPath(filter))];
    case "cms":
      return [screenQuery(cmsPath(filter))];
    case "matching":
      return [screenQuery(matchingPath(filter))];
    case "refunds":
      return [screenQuery(refundsPath(filter))];
  }
}

/** Start every first-open query of a screen at once. Resolves when all have settled; never rejects (a failed prefetch is simply a cold screen later). */
export async function prefetchScreen(qc: QueryClient, screen: ScreenKey, filter: Filter): Promise<void> {
  try {
    await Promise.all(screenQueries(screen, filter).map((q) => qc.prefetchQuery(q).catch(() => undefined)));
  } catch {
    /* prefetching is an optimisation only */
  }
}

export type CancelFn = () => void;
export interface IdleEnv {
  /** Run `cb` when the browser is idle; returns a canceller. */
  requestIdle: (cb: () => void) => CancelFn;
  /** Run `cb` after `ms`; returns a canceller. */
  setTimeout: (cb: () => void, ms: number) => CancelFn;
  /** Defaults to navigator.connection.saveData. */
  saveData: () => boolean;
  prefetch: (qc: QueryClient, screen: ScreenKey, filter: Filter) => Promise<void>;
  delayMs: number;
}

const IDLE_START_DELAY_MS = 2000;
const IDLE_FALLBACK_MS = 1500;

function defaultEnv(): IdleEnv {
  return {
    requestIdle: (cb) => {
      const w = globalThis as unknown as { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number; cancelIdleCallback?: (id: number) => void };
      if (typeof w.requestIdleCallback === "function") {
        const id = w.requestIdleCallback(() => cb(), { timeout: 5000 });
        return () => w.cancelIdleCallback?.(id);
      }
      const id = setTimeout(cb, IDLE_FALLBACK_MS);
      return () => clearTimeout(id);
    },
    setTimeout: (cb, ms) => {
      const id = setTimeout(cb, ms);
      return () => clearTimeout(id);
    },
    saveData: () => typeof navigator !== "undefined" && (navigator as unknown as { connection?: { saveData?: boolean } }).connection?.saveData === true,
    prefetch: prefetchScreen,
    delayMs: IDLE_START_DELAY_MS,
  };
}

/** After `delayMs` (2 s) prefetch every OTHER screen, one at a time and only when the browser is idle, in navigation order. Does nothing on a
 * "save data" connection. Returns a cancel function: no further screen is started after it is called (call it when the filter changes or the workspace goes away). */
export function scheduleIdlePrefetch(qc: QueryClient, current: ScreenKey | null, filter: Filter, opts: Partial<IdleEnv> = {}): CancelFn {
  const env: IdleEnv = { ...defaultEnv(), ...opts };
  if (env.saveData()) return () => {};
  const queue = SCREEN_ORDER.filter((k) => k !== current);
  let cancelled = false;
  let cancelPending: CancelFn | null = null;
  function next() {
    if (cancelled) return;
    const screen = queue.shift();
    if (!screen) return;
    cancelPending = env.requestIdle(() => {
      if (cancelled) return;
      // the next screen is only scheduled once this one has settled, so two are never in flight together
      void env.prefetch(qc, screen, filter).then(next, next);
    });
  }
  cancelPending = env.setTimeout(next, env.delayMs);
  return () => {
    cancelled = true;
    cancelPending?.();
    cancelPending = null;
  };
}
