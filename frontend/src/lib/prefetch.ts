// Warm the query cache before a screen is opened: on intent (hover / focus / touch / click on a nav link) and, quietly, when the app is idle.
// Every query here is built from the shared path builders (lib/paths.ts) and the same option builders the screens use, so a prefetched
// entry has exactly the key the screen reads. prefetchQuery skips data still fresh under the client's staleTime and never throws.
import type { FetchQueryOptions, QueryClient } from "@tanstack/react-query";
import { ApiError, apiQuery, noticesQuery, screenQuery, type Filter } from "./api";
import { cmsPath, exceptionBillsPath, exceptionStripPath, floatPath, matchingPath, refundsPath, screenPath, summaryTablesPath, taskStoresPath, taskTypesPath } from "./paths";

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
        apiQuery<unknown>(taskTypesPath(filter)),
        apiQuery<unknown>(exceptionStripPath(filter)),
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

let suspended = false;
/** Sign-out: nothing may be prefetched (a request now would be a 401, or worse, would refill the cache that was just cleared). */
export function suspendPrefetch(): void {
  suspended = true;
}
/** Prefetching works again (a failed sign-out, or the workspace mounting for the next sign-in). */
export function resumePrefetch(): void {
  suspended = false;
}

export interface PrefetchResult {
  /** True when any query answered 401: the session is gone, so nothing more should be warmed. */
  unauthorized: boolean;
}

/** Start every first-open query of a screen at once. Resolves when all have settled; never rejects (a failed prefetch is simply a cold screen later).
 * Same behaviour as prefetchQuery (data still fresh under the client's staleTime is not asked for again), but it reports a 401. */
export async function prefetchScreen(qc: QueryClient, screen: ScreenKey, filter: Filter): Promise<PrefetchResult> {
  const result: PrefetchResult = { unauthorized: false };
  if (suspended) return result;
  try {
    await Promise.all(
      screenQueries(screen, filter).map((q) =>
        qc.fetchQuery(q).then(
          () => undefined,
          (error: unknown) => {
            if (error instanceof ApiError && error.status === 401) result.unauthorized = true;
          },
        ),
      ),
    );
  } catch {
    /* prefetching is an optimisation only */
  }
  return result;
}

export type CancelFn = () => void;
export interface IdleEnv {
  /** Run `cb` when the browser is idle; returns a canceller. */
  requestIdle: (cb: () => void) => CancelFn;
  /** Run `cb` after `ms`; returns a canceller. */
  setTimeout: (cb: () => void, ms: number) => CancelFn;
  /** Defaults to navigator.connection.saveData. */
  saveData: () => boolean;
  prefetch: (qc: QueryClient, screen: ScreenKey, filter: Filter) => Promise<PrefetchResult | undefined>;
  delayMs: number;
  /** True while anything else is fetching (the visible page's own reads). Checked BEFORE each step, never during one. Default: qc.isFetching() > 0. */
  isBusy: () => boolean;
  now: () => number;
  /** When busy, look again after this long. */
  retryMs: number;
  /** Give up on the whole queue after waiting this long for one step. */
  giveUpMs: number;
}

const IDLE_START_DELAY_MS = 2000;
const IDLE_FALLBACK_MS = 1500;
const BUSY_RETRY_MS = 1000;
const BUSY_GIVE_UP_MS = 60_000;

function defaultEnv(qc: QueryClient): IdleEnv {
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
    isBusy: () => qc.isFetching() > 0,
    now: () => Date.now(),
    retryMs: BUSY_RETRY_MS,
    giveUpMs: BUSY_GIVE_UP_MS,
  };
}

/** After `delayMs` (2 s) prefetch every OTHER screen, one at a time, in navigation order, only when the browser is idle AND nothing else is being
 * fetched (an idle main thread says nothing about the server: the visible page may still be waiting on a slow read). The busy check is made before each
 * step; if busy it looks again after `retryMs`, and the whole queue ends quietly after `giveUpMs` of waiting. It also ends on a 401 and does nothing on a
 * "save data" connection or while suspended. Returns a cancel function: no further screen is started after it is called (call it when the filter
 * changes or the workspace goes away). */
export function scheduleIdlePrefetch(qc: QueryClient, current: ScreenKey | null, filter: Filter, opts: Partial<IdleEnv> = {}): CancelFn {
  const env: IdleEnv = { ...defaultEnv(qc), ...opts };
  if (env.saveData()) return () => {};
  const queue = SCREEN_ORDER.filter((k) => k !== current);
  let cancelled = false;
  let cancelPending: CancelFn | null = null;
  let waitingSince: number | null = null;
  const stop = () => {
    cancelled = true;
    queue.length = 0;
  };
  function next() {
    if (cancelled || suspended) return;
    const screen = queue[0];
    if (!screen) return;
    cancelPending = env.requestIdle(() => {
      if (cancelled || suspended) return;
      if (env.isBusy()) {
        const now = env.now();
        waitingSince ??= now;
        if (now - waitingSince >= env.giveUpMs) return stop();
        cancelPending = env.setTimeout(next, env.retryMs);
        return;
      }
      waitingSince = null;
      queue.shift();
      // the next screen is only scheduled once this one has settled, so two are never in flight together
      env.prefetch(qc, screen, filter).then(
        (r) => {
          if (r && r.unauthorized) stop();
          else next();
        },
        next,
      );
    });
  }
  cancelPending = env.setTimeout(next, env.delayMs);
  return () => {
    cancelled = true;
    cancelPending?.();
    cancelPending = null;
  };
}
