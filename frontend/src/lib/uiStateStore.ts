// The place a screen's own choices (tab, search, status, sort, page, open sections, scroll) are remembered while the person is signed in.
// Pure: no React, no import from api.ts (api.ts imports this one, so the 401 path can clear it). Values are JSON in sessionStorage under
// "mop.ui.<key>"; a Map is the source of truth during the page's life. Storage that is missing or throws is simply not used.
export type UiStorage = Pick<Storage, "getItem" | "setItem" | "removeItem" | "key" | "length">;

export const UI_PREFIX = "mop.ui.";

export interface UiStore {
  get<T>(key: string, initial: T): T;
  set<T>(key: string, value: T): void;
  subscribe(key: string, fn: () => void): () => void;
  clear(): void;
}

export function createUiStore(storage?: UiStorage): UiStore {
  const memory = new Map<string, { value: unknown; json: string }>();
  const tried = new Set<string>(); // keys already looked up in storage (a miss or bad JSON is not looked up again)
  const subscribers = new Map<string, Set<() => void>>();

  function hydrate(key: string): { value: unknown; json: string } | undefined {
    const hit = memory.get(key);
    if (hit) return hit;
    if (!storage || tried.has(key)) return undefined;
    tried.add(key);
    try {
      const raw = storage.getItem(UI_PREFIX + key);
      if (raw === null || raw === undefined) return undefined;
      const entry = { value: JSON.parse(raw) as unknown, json: raw };
      memory.set(key, entry);
      return entry;
    } catch {
      return undefined; // invalid JSON or unreadable storage: behave as if nothing was remembered
    }
  }

  function notify(key: string) {
    subscribers.get(key)?.forEach((fn) => {
      try {
        fn();
      } catch {
        /* a subscriber must never break the store */
      }
    });
  }

  return {
    get<T>(key: string, initial: T): T {
      const hit = hydrate(key);
      return hit ? (hit.value as T) : initial;
    },
    set<T>(key: string, value: T): void {
      const json = JSON.stringify(value);
      if (json === undefined) {
        // undefined is "forget this key"
        const had = hydrate(key) !== undefined;
        memory.delete(key);
        tried.add(key);
        try {
          storage?.removeItem(UI_PREFIX + key);
        } catch {
          /* storage unavailable */
        }
        if (had) notify(key);
        return;
      }
      const current = hydrate(key);
      if (current && current.json === json) return;
      // keep the caller's own object out of reach of later mutation: what is read back is what was stored
      memory.set(key, { value: JSON.parse(json) as unknown, json });
      tried.add(key);
      try {
        storage?.setItem(UI_PREFIX + key, json);
      } catch {
        /* quota or blocked: still remembered for this page's life */
      }
      notify(key);
    },
    subscribe(key: string, fn: () => void): () => void {
      let set = subscribers.get(key);
      if (!set) subscribers.set(key, (set = new Set()));
      set.add(fn);
      return () => void set!.delete(fn);
    },
    clear(): void {
      if (storage) {
        try {
          const keys: string[] = [];
          for (let i = 0; i < storage.length; i++) {
            const k = storage.key(i);
            if (k && k.startsWith(UI_PREFIX)) keys.push(k);
          }
          for (const k of keys) storage.removeItem(k);
        } catch {
          /* storage unavailable: nothing was kept there */
        }
      }
      memory.clear();
      tried.clear();
      const all = [...subscribers.values()].flatMap((s) => [...s]);
      all.forEach((fn) => {
        try {
          fn();
        } catch {
          /* ignore */
        }
      });
    },
  };
}

function browserStorage(): UiStorage | undefined {
  try {
    return typeof window !== "undefined" ? window.sessionStorage : undefined;
  } catch {
    return undefined; // blocked storage throws on access
  }
}

/** The one store the app uses. Memory only where there is no window (the server shell). */
export const uiStore: UiStore = createUiStore(browserStorage());

/** Sign-out and a 401: nothing a person chose on screen may be seen by the next one. */
export function clearUiState(): void {
  uiStore.clear();
}
