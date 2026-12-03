import { describe, expect, it } from "bun:test";
import { QueryClient, dehydrate, hydrate } from "@tanstack/react-query";
import {
  PERSIST_KEY,
  PERSIST_MAX_AGE_MS,
  PERSIST_MAX_BYTES,
  clearPersistedCache,
  persistBuster,
  restoreCache,
  serializeCache,
  shouldPersist,
} from "../src/lib/queryPersist";

const BUILD = "build-1";
const NOW = 1_700_000_000_000;

function clientWith(entries: [readonly unknown[], unknown][]) {
  const client = new QueryClient();
  for (const [key, data] of entries) client.setQueryData(key, data);
  return client;
}

describe("shouldPersist", () => {
  it("persists screen and notices keys within the size limit", () => {
    expect(shouldPersist(["screen", "/summary"], 10)).toBe(true);
    expect(shouldPersist(["notices", "x=1"], 10)).toBe(true);
    expect(shouldPersist(["screen", "/summary"], PERSIST_MAX_BYTES)).toBe(true);
  });
  it("refuses other keys", () => {
    expect(shouldPersist(["me"], 10)).toBe(false);
    expect(shouldPersist(["bootstrap"], 10)).toBe(false);
    expect(shouldPersist(["uploads", "sources"], 10)).toBe(false);
    expect(shouldPersist([], 10)).toBe(false);
  });
  it("refuses an oversized entry", () => {
    expect(shouldPersist(["screen", "/summary"], PERSIST_MAX_BYTES + 1)).toBe(false);
  });
});

describe("persistBuster", () => {
  it("changes with either argument and is stable", () => {
    const a = persistBuster("b1", "v1");
    expect(persistBuster("b1", "v1")).toBe(a);
    expect(persistBuster("b2", "v1")).not.toBe(a);
    expect(persistBuster("b1", "v2")).not.toBe(a);
    expect(persistBuster("b1", null)).not.toBe(a);
  });
});

describe("serializeCache", () => {
  it("keeps screen and notices, drops other keys", () => {
    const client = clientWith([
      [["screen", "/a"], { x: 1 }],
      [["notices", "q"], { y: 2 }],
      [["me"], { id: 1 }],
      [["uploads", "sources"], [1]],
    ]);
    const blob = serializeCache(dehydrate(client), BUILD, "v1", NOW);
    expect(blob).not.toBeNull();
    const parsed = JSON.parse(blob as string);
    expect(parsed.v).toBe(1);
    expect(parsed.savedAt).toBe(NOW);
    expect(parsed.buster).toBe(BUILD);
    expect(parsed.version).toBe("v1");
    const keys = parsed.state.queries.map((q: { queryKey: unknown[] }) => q.queryKey[0]).sort();
    expect(keys).toEqual(["notices", "screen"]);
  });
  it("drops oversized and non-success queries", () => {
    const client = clientWith([
      [["screen", "/small"], { x: 1 }],
      [["screen", "/big"], { s: "x".repeat(PERSIST_MAX_BYTES + 10) }],
    ]);
    const dehydrated = dehydrate(client);
    dehydrated.queries.push({
      queryKey: ["screen", "/err"],
      queryHash: '["screen","/err"]',
      state: { ...dehydrated.queries[0].state, status: "error", data: undefined },
    } as never);
    const parsed = JSON.parse(serializeCache(dehydrated, BUILD, null, NOW) as string);
    expect(parsed.state.queries.map((q: { queryKey: unknown[] }) => q.queryKey[1])).toEqual(["/small"]);
    expect(parsed.version).toBeNull();
  });
  it("returns null when nothing qualifies", () => {
    expect(serializeCache(dehydrate(clientWith([[["me"], {}]])), BUILD, null, NOW)).toBeNull();
    expect(serializeCache(dehydrate(new QueryClient()), BUILD, null, NOW)).toBeNull();
  });
});

describe("restoreCache", () => {
  const good = () => serializeCache(dehydrate(clientWith([[["screen", "/a"], { x: 1 }]])), BUILD, "v7", NOW) as string;

  it("round-trips into a fresh query client", () => {
    const restored = restoreCache(good(), BUILD, NOW + 1000);
    expect(restored).not.toBeNull();
    expect(restored?.version).toBe("v7");
    const target = new QueryClient();
    hydrate(target, restored!.state);
    expect(target.getQueryData(["screen", "/a"])).toEqual({ x: 1 });
  });
  it("returns null for missing or malformed input", () => {
    expect(restoreCache(null, BUILD, NOW)).toBeNull();
    expect(restoreCache("", BUILD, NOW)).toBeNull();
    expect(restoreCache("{not json", BUILD, NOW)).toBeNull();
    expect(restoreCache("123", BUILD, NOW)).toBeNull();
    expect(restoreCache("null", BUILD, NOW)).toBeNull();
    expect(restoreCache(JSON.stringify({ v: 1, savedAt: NOW, buster: BUILD }), BUILD, NOW)).toBeNull();
  });
  it("returns null for the wrong format version", () => {
    const blob = JSON.parse(good());
    blob.v = 2;
    expect(restoreCache(JSON.stringify(blob), BUILD, NOW)).toBeNull();
  });
  it("never restores a different build", () => {
    expect(restoreCache(good(), "build-2", NOW)).toBeNull();
  });
  it("returns null when older than 30 minutes", () => {
    expect(restoreCache(good(), BUILD, NOW + PERSIST_MAX_AGE_MS)).not.toBeNull();
    expect(restoreCache(good(), BUILD, NOW + PERSIST_MAX_AGE_MS + 1)).toBeNull();
  });
});

describe("clearPersistedCache", () => {
  it("removes the key from the storage", () => {
    const removed: string[] = [];
    clearPersistedCache({ removeItem: (k: string) => void removed.push(k) });
    expect(removed).toEqual([PERSIST_KEY]);
  });
  it("never throws", () => {
    expect(() =>
      clearPersistedCache({
        removeItem: () => {
          throw new Error("denied");
        },
      }),
    ).not.toThrow();
  });
  it("is harmless with no storage available", () => {
    expect(() => clearPersistedCache()).not.toThrow();
  });
});
