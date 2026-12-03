import { QueryClient, dehydrate, hydrate } from "@tanstack/react-query";
import { PERSIST_KEY, onPersistedCacheCleared, restoreCache, serializeCache, shouldPersist } from "./queryPersist";

// __BUILD_ID__ is declared in vite-env.d.ts and defined by vite.config.ts.
const BUILD_ID = typeof __BUILD_ID__ !== "undefined" ? __BUILD_ID__ : "dev";

/** One client for the whole app: figures stay fresh 5 minutes (no refetch on revisit) and are kept 30 minutes. There is deliberately NO global placeholderData:
 * old figures under a new heading are worse than a loading state, so a screen that wants to keep the previous result opts in itself. */
export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { staleTime: 5 * 60_000, gcTime: 30 * 60_000, retry: false, refetchOnWindowFocus: false } },
  });
}

let seenVersion: string | null = null;
let requestWrite: (() => void) | null = null;
export const getSeenVersion = () => seenVersion;
/** The data version last seen from the server; mirrored into the persisted blob so a restored cache is checked against it on the first poll. */
export function setSeenVersion(v: string | null) {
  if (v === seenVersion) return;
  seenVersion = v;
  requestWrite?.();
}

const WRITE_DELAY_MS = 1000;

/** Browser only. Restores the cache saved by this tab (same build, under 30 minutes old), then saves it again (debounced, and on pagehide). Returns an unsubscribe. */
export function installPersistence(client: QueryClient, options: { delayMs?: number } = {}): () => void {
  if (typeof window === "undefined") return () => {};
  let storage: Storage | null = null;
  try {
    storage = window.sessionStorage;
  } catch {
    storage = null;
  }
  if (!storage) return () => {};
  const store = storage;
  const delayMs = options.delayMs ?? WRITE_DELAY_MS;

  try {
    const restored = restoreCache(store.getItem(PERSIST_KEY), BUILD_ID, Date.now());
    if (restored) {
      hydrate(client, restored.state);
      if (restored.version) seenVersion = restored.version;
    }
  } catch {
    /* a bad blob is ignored: the page loads normally */
  }

  let timer: ReturnType<typeof setTimeout> | null = null;
  let blocked = false;
  let blockedAt = 0;
  function write() {
    timer = null;
    if (blocked) return;
    try {
      const dehydrated = dehydrate(client, { shouldDehydrateQuery: (q) => q.state.status === "success" && shouldPersist(q.queryKey, 0) });
      const blob = serializeCache(dehydrated, BUILD_ID, seenVersion, Date.now());
      if (blob === null) store.removeItem(PERSIST_KEY);
      else store.setItem(PERSIST_KEY, blob);
    } catch {
      // storage full or blocked: the page works without it, but an older snapshot must not be restored later
      try {
        store.removeItem(PERSIST_KEY);
      } catch {
        /* nothing more can be done */
      }
    }
  }
  function schedule() {
    if (blocked || timer !== null) return;
    timer = setTimeout(write, delayMs);
  }
  requestWrite = schedule;

  const unsubscribeCache = client.getQueryCache().subscribe((event) => {
    // Only a signed-in transition lifts the block that a sign-out / 401 put on writing: a me / bootstrap result that arrived AFTER the block was set.
    if (blocked && event.type === "updated" && event.action.type === "success" && (event.query.queryKey[0] === "me" || event.query.queryKey[0] === "bootstrap") && event.query.state.dataUpdatedAt > blockedAt) blocked = false;
    schedule();
  });
  const unsubscribeCleared = onPersistedCacheCleared(() => {
    // Sign-out or a 401: nothing of this user may be written again, and nothing of theirs may show for the next one.
    blocked = true;
    blockedAt = Date.now();
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    seenVersion = null;
    setTimeout(() => client.clear(), 0);
  });
  const onHide = () => {
    if (timer !== null) clearTimeout(timer);
    write();
  };
  window.addEventListener("pagehide", onHide);

  return () => {
    unsubscribeCache();
    unsubscribeCleared();
    window.removeEventListener("pagehide", onHide);
    if (timer !== null) clearTimeout(timer);
    requestWrite = null;
  };
}
