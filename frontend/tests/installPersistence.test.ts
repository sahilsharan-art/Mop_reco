import { afterEach, beforeEach, describe, expect, it } from "bun:test";
import { QueryClient } from "@tanstack/react-query";
import { installPersistence, makeQueryClient } from "../src/lib/queryClient";
import { PERSIST_KEY, clearPersistedCache } from "../src/lib/queryPersist";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const DELAY = 10;

function stubStorage(opts: { failSet?: boolean } = {}) {
  const data = new Map<string, string>();
  const calls = { set: 0, remove: [] as string[] };
  const storage = {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => {
      if (opts.failSet) throw new Error("quota");
      calls.set++;
      data.set(k, v);
    },
    removeItem: (k: string) => {
      calls.remove.push(k);
      data.delete(k);
    },
  };
  return { storage: storage as unknown as Storage, data, calls };
}

let handlers: Record<string, () => void>;
let stop: (() => void) | null = null;

function setup(storage: Storage) {
  handlers = {};
  (globalThis as Record<string, unknown>).window = {
    sessionStorage: storage,
    addEventListener: (name: string, fn: () => void) => void (handlers[name] = fn),
    removeEventListener: (name: string) => void delete handlers[name],
  };
  const client = new QueryClient();
  stop = installPersistence(client, { delayMs: DELAY });
  return client;
}

afterEach(() => {
  stop?.();
  stop = null;
  delete (globalThis as Record<string, unknown>).window;
});

describe("makeQueryClient", () => {
  it("has the cache defaults and no global placeholderData", () => {
    const q = makeQueryClient().getDefaultOptions().queries!;
    expect(q.staleTime).toBe(5 * 60_000);
    expect(q.gcTime).toBe(30 * 60_000);
    expect(q.retry).toBe(false);
    expect(q.refetchOnWindowFocus).toBe(false);
    expect("placeholderData" in q).toBe(false);
  });
});

describe("installPersistence", () => {
  let s: ReturnType<typeof stubStorage>;
  beforeEach(() => {
    s = stubStorage();
  });

  it("writes the cache after the debounce", async () => {
    const client = setup(s.storage);
    client.setQueryData(["screen", "/a"], { x: 1 });
    await sleep(DELAY * 4);
    expect(s.data.has(PERSIST_KEY)).toBe(true);
  });

  it("a pending write does not happen after the cache is cleared", async () => {
    const client = setup(s.storage);
    client.setQueryData(["screen", "/a"], { x: 1 });
    clearPersistedCache();
    await sleep(DELAY * 4);
    expect(s.calls.set).toBe(0);
    expect(s.data.has(PERSIST_KEY)).toBe(false);
  });

  it("pagehide after the clear writes nothing", async () => {
    const client = setup(s.storage);
    client.setQueryData(["screen", "/a"], { x: 1 });
    clearPersistedCache();
    await sleep(DELAY * 2);
    client.setQueryData(["screen", "/b"], { y: 2 });
    handlers.pagehide();
    expect(s.calls.set).toBe(0);
  });

  it("writing resumes only after a signed-in transition (a me/bootstrap result newer than the block)", async () => {
    const client = setup(s.storage);
    clearPersistedCache();
    await sleep(DELAY * 2);
    // other data arriving does not lift the block
    client.setQueryData(["screen", "/a"], { x: 1 });
    await sleep(DELAY * 4);
    expect(s.calls.set).toBe(0);
    // a signed-in transition does
    client.setQueryData(["bootstrap"], { user: 1 });
    client.setQueryData(["screen", "/b"], { y: 2 });
    await sleep(DELAY * 4);
    expect(s.data.has(PERSIST_KEY)).toBe(true);
  });

  it("a me / bootstrap result at or before the moment of the block does not lift it", async () => {
    const client = setup(s.storage);
    const realNow = Date.now;
    Date.now = () => 1_000_000;
    try {
      clearPersistedCache(); // blockedAt = 1,000,000
    } finally {
      Date.now = realNow;
    }
    await sleep(DELAY * 2);
    client.setQueryData(["me"], { id: 1 }, { updatedAt: 999_999 }); // before the block
    client.setQueryData(["bootstrap"], { user: 1 }, { updatedAt: 1_000_000 }); // exactly at the block
    client.setQueryData(["screen", "/a"], { x: 1 });
    await sleep(DELAY * 4);
    expect(s.calls.set).toBe(0);
    expect(s.data.has(PERSIST_KEY)).toBe(false);
  });

  it("a failed write removes the older snapshot so it cannot be restored later", async () => {
    const f = stubStorage({ failSet: true });
    f.data.set(PERSIST_KEY, "old snapshot");
    const client = setup(f.storage);
    client.setQueryData(["screen", "/a"], { x: 1 });
    await sleep(DELAY * 4);
    expect(f.calls.remove).toContain(PERSIST_KEY);
    expect(f.data.has(PERSIST_KEY)).toBe(false);
  });
});
