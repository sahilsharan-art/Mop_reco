import { describe, expect, it } from "bun:test";
import { createUiStore, UI_PREFIX } from "../src/lib/uiStateStore";

function fakeStorage(opts: { throwOn?: ("get" | "set" | "remove" | "key")[] } = {}) {
  const data = new Map<string, string>();
  const fail = (op: "get" | "set" | "remove" | "key") => {
    if (opts.throwOn?.includes(op)) throw new Error("blocked");
  };
  const storage = {
    getItem: (k: string) => (fail("get"), data.get(k) ?? null),
    setItem: (k: string, v: string) => (fail("set"), void data.set(k, v)),
    removeItem: (k: string) => (fail("remove"), void data.delete(k)),
    key: (i: number) => (fail("key"), [...data.keys()][i] ?? null),
    get length() {
      return data.size;
    },
  };
  return { storage, data };
}

describe("uiStateStore", () => {
  it("returns the initial value until something is set, then round-trips", () => {
    const s = createUiStore(fakeStorage().storage);
    expect(s.get("a", 5)).toBe(5);
    s.set("a", 7);
    expect(s.get("a", 5)).toBe(7);
    s.set("o", { x: [1, 2] });
    expect(s.get("o", null)).toEqual({ x: [1, 2] });
  });

  it("returns the same reference until set is called with a different value", () => {
    const s = createUiStore(fakeStorage().storage);
    s.set("o", { x: 1 });
    const first = s.get<{ x: number }>("o", { x: 0 });
    expect(s.get("o", { x: 0 })).toBe(first);
    s.set("o", { x: 1 }); // equal: no change
    expect(s.get("o", { x: 0 })).toBe(first);
    s.set("o", { x: 2 });
    expect(s.get("o", { x: 0 })).not.toBe(first);
  });

  it("does not notify for an equal value, and notifies only that key's subscribers", () => {
    const s = createUiStore(fakeStorage().storage);
    let a = 0;
    let b = 0;
    s.subscribe("a", () => a++);
    s.subscribe("b", () => b++);
    s.set("a", 1);
    expect([a, b]).toEqual([1, 0]);
    s.set("a", 1);
    expect([a, b]).toEqual([1, 0]);
    s.set("b", "x");
    expect([a, b]).toEqual([1, 1]);
  });

  it("an unsubscribed listener is not called", () => {
    const s = createUiStore();
    let n = 0;
    const off = s.subscribe("a", () => n++);
    off();
    s.set("a", 1);
    expect(n).toBe(0);
  });

  it("persists under mop.ui.<key> and a new store over the same storage reads it back", () => {
    const f = fakeStorage();
    createUiStore(f.storage).set("screen.float.page", 3);
    expect(f.data.get(UI_PREFIX + "screen.float.page")).toBe("3");
    expect(createUiStore(f.storage).get("screen.float.page", 0)).toBe(3);
  });

  it("clear() empties every mop.ui. key (and only those) and notifies", () => {
    const f = fakeStorage();
    f.data.set("other.key", "keep");
    const s = createUiStore(f.storage);
    let n = 0;
    s.subscribe("a", () => n++);
    s.set("a", 1);
    s.set("b", 2);
    n = 0;
    s.clear();
    expect([...f.data.keys()]).toEqual(["other.key"]);
    expect(s.get("a", "init")).toBe("init");
    expect(n).toBe(1);
  });

  it("invalid JSON in storage is ignored", () => {
    const f = fakeStorage();
    f.data.set(UI_PREFIX + "a", "{not json");
    const s = createUiStore(f.storage);
    expect(s.get("a", 9)).toBe(9);
    s.set("a", 1);
    expect(s.get("a", 9)).toBe(1);
  });

  it("storage that throws never throws out", () => {
    const s = createUiStore(fakeStorage({ throwOn: ["get", "set", "remove", "key"] }).storage);
    expect(s.get("a", 1)).toBe(1);
    expect(() => s.set("a", 2)).not.toThrow();
    expect(s.get("a", 1)).toBe(2); // still remembered for this page's life
    expect(() => s.clear()).not.toThrow();
    expect(s.get("a", 1)).toBe(1);
  });

  it("works with no storage at all", () => {
    const s = createUiStore();
    s.set("a", [1]);
    expect(s.get("a", [])).toEqual([1]);
    s.clear();
    expect(s.get("a", [])).toEqual([]);
  });

  it("setting undefined forgets the key", () => {
    const f = fakeStorage();
    const s = createUiStore(f.storage);
    s.set("a", 1);
    s.set("a", undefined);
    expect(f.data.size).toBe(0);
    expect(s.get("a", 5)).toBe(5);
  });

  it("a subscriber that throws does not stop the others", () => {
    const s = createUiStore();
    let ok = 0;
    s.subscribe("a", () => {
      throw new Error("x");
    });
    s.subscribe("a", () => ok++);
    s.set("a", 1);
    expect(ok).toBe(1);
  });
});
