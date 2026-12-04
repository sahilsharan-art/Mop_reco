import { describe, expect, it } from "bun:test";
import { addIds, changedSince, pickAllowed, scrollFallback, scrollTarget, toggleId } from "../src/lib/uiState";
import { createUiStore } from "../src/lib/uiStateStore";
import { expandFilter, hydrateFilter, sameFilter, sanitizeFilter, toStored, type BootstrapFacts, type FilterShape } from "../src/lib/workspaceFilter";

describe("scrollTarget", () => {
  it("is reachable once the page is tall enough", () => {
    expect(scrollTarget(800, 2000, 700)).toBe(800); // 1300 >= 800
    expect(scrollTarget(1300, 2000, 700)).toBe(1300); // exactly the end
  });
  it("is not reachable while the content is still short", () => {
    expect(scrollTarget(800, 900, 700)).toBeNull();
    expect(scrollTarget(1301, 2000, 700)).toBeNull();
  });
  it("nothing saved is the top, always reachable", () => {
    expect(scrollTarget(0, 100, 700)).toBe(0);
    expect(scrollTarget(-5, 100, 700)).toBe(0);
    expect(scrollTarget(Number.NaN, 100, 700)).toBe(0);
  });
});

describe("changedSince", () => {
  it("nothing seen before is never a change (a restored page is not wiped on mount)", () => {
    expect(changedSince(null, "a")).toBe(false);
  });
  it("the same value is not a change", () => {
    expect(changedSince("a", "a")).toBe(false);
  });
  it("a different value is", () => {
    expect(changedSince("a", "b")).toBe(true);
    expect(changedSince("a", "")).toBe(true);
  });
});

describe("set helpers behind useUiSet", () => {
  it("toggle adds then removes, without touching the input", () => {
    const a = ["x"];
    expect(toggleId(a, "y")).toEqual(["x", "y"]);
    expect(toggleId(["x", "y"], "x")).toEqual(["y"]);
    expect(a).toEqual(["x"]);
  });
  it("add keeps order and skips ids already present", () => {
    expect(addIds(["a"], ["b", "a", "c", "b"])).toEqual(["a", "b", "c"]);
    expect(addIds([], [])).toEqual([]);
  });
  it("an array round-trips to a Set and back", () => {
    const ids = addIds([], ["2026-07-01", "2026-07-02"]);
    expect([...new Set(ids)]).toEqual(ids);
  });
});

describe("pickAllowed", () => {
  it("keeps a value that is still allowed", () => {
    expect(pickAllowed("store", ["store", "mid_axis"], "store")).toBe("store");
    expect(pickAllowed("", ["", "all", "open"], "")).toBe("");
  });
  it("an unknown value (a master that was removed, an option that changed) falls back", () => {
    expect(pickAllowed("old_master", ["store", "mid_axis"], "store")).toBe("store");
    expect(pickAllowed("done", ["", "all", "open"], "")).toBe("");
  });
  it("nothing allowed at all falls back", () => {
    expect(pickAllowed("x", [], "dflt")).toBe("dflt");
  });
});

const defaults: FilterShape = { run_id: "7", date_from: "2026-04-01", date_to: "2026-11-24", store: "", region: "", cluster: "" };
const facts: BootstrapFacts = {
  run_id: 7,
  date_from: "2026-04-01",
  date_to: "2026-11-24",
  stores: ["ABD", "AGT"],
  hierarchy: {
    has_any: true,
    stores: [
      { store: "ABD", region: "R1", cluster: "BR1" },
      { store: "AGT", region: "R2", cluster: "BR2" },
    ],
  },
};
const chosen = { date_from: "2026-07-01", date_to: "2026-07-31", store: "ABD", region: "R1", cluster: "BR1" };

describe("toStored / expandFilter (what is remembered)", () => {
  it("the run is never stored", () => {
    const stored = toStored({ ...defaults, store: "ABD" }, defaults);
    expect("run_id" in stored).toBe(false);
    expect(JSON.stringify(stored)).not.toContain("run_id");
  });
  it("dates equal to the defaults are stored as empty, and an explicit date is kept", () => {
    expect(toStored({ ...defaults, store: "ABD" }, defaults)).toEqual({ date_from: "", date_to: "", store: "ABD", region: "", cluster: "" });
    expect(toStored({ ...defaults, date_from: "2026-07-01" }, defaults)).toMatchObject({ date_from: "2026-07-01", date_to: "" });
  });
  it("defaults saved as empty are re-expanded with a NEWER run's defaults (a longer range is not hidden)", () => {
    const stored = toStored({ ...defaults, store: "ABD" }, defaults);
    const newer: FilterShape = { ...defaults, run_id: "8", date_to: "2026-12-10" };
    const out = expandFilter(stored, newer);
    expect([out.run_id, out.date_from, out.date_to, out.store]).toEqual(["8", "2026-04-01", "2026-12-10", "ABD"]);
  });
  it("an explicit date survives a newer run, and run_id is always the default one", () => {
    const stored = { ...toStored({ ...defaults, date_from: "2026-07-01", date_to: "2026-07-31" }, defaults), run_id: "3" };
    const out = expandFilter(stored, { ...defaults, run_id: "8" });
    expect([out.run_id, out.date_from, out.date_to]).toEqual(["8", "2026-07-01", "2026-07-31"]);
  });
  it("something that is not an object expands to the defaults", () => {
    expect(expandFilter(null, defaults)).toEqual(defaults);
    expect(expandFilter("x", defaults)).toEqual(defaults);
  });
});

describe("sanitizeFilter", () => {
  it("keeps a valid explicit filter", () => {
    expect(sanitizeFilter(chosen, facts, defaults)).toEqual({ ...chosen, run_id: "7" });
  });
  it("a run saved by an earlier build is ignored: the run is always the default one", () => {
    expect(sanitizeFilter({ ...chosen, run_id: "6" }, facts, defaults).run_id).toBe("7");
    expect(sanitizeFilter({ ...chosen, run_id: "99" }, facts, defaults).run_id).toBe("7");
  });
  it("dates outside the latest run's range fall back to the default dates", () => {
    const out = sanitizeFilter({ ...chosen, date_from: "2026-01-01" }, facts, defaults);
    expect([out.date_from, out.date_to]).toEqual([defaults.date_from, defaults.date_to]);
  });
  it("empty dates mean the defaults; one empty, reversed or garbled falls back", () => {
    expect(sanitizeFilter({ ...chosen, date_from: "", date_to: "" }, facts, defaults).date_to).toBe(defaults.date_to);
    expect(sanitizeFilter({ ...chosen, date_from: "2026-08-01", date_to: "2026-07-01" }, facts, defaults).date_from).toBe(defaults.date_from);
    expect(sanitizeFilter({ ...chosen, date_from: "garbage" }, facts, defaults).date_to).toBe(defaults.date_to);
  });
  it("one explicit date plus one default date is kept, in both orders", () => {
    const a = sanitizeFilter({ ...chosen, date_from: "2026-07-01", date_to: "" }, facts, defaults);
    expect([a.date_from, a.date_to]).toEqual(["2026-07-01", defaults.date_to]);
    const b = sanitizeFilter({ ...chosen, date_from: "", date_to: "2026-07-31" }, facts, defaults);
    expect([b.date_from, b.date_to]).toEqual([defaults.date_from, "2026-07-31"]);
  });
  it("an explicit date outside the range, with a default partner, sends both back to the defaults", () => {
    const out = sanitizeFilter({ ...chosen, date_from: "2026-01-01", date_to: "" }, facts, defaults);
    expect([out.date_from, out.date_to]).toEqual([defaults.date_from, defaults.date_to]);
  });
  it("a pair that is reversed after expansion falls back to the defaults", () => {
    const out = sanitizeFilter({ ...chosen, date_from: "2026-12-01", date_to: "" }, facts, defaults);
    expect([out.date_from, out.date_to]).toEqual([defaults.date_from, defaults.date_to]);
    const rev = sanitizeFilter({ ...chosen, date_from: "", date_to: "2026-03-01" }, facts, defaults);
    expect([rev.date_from, rev.date_to]).toEqual([defaults.date_from, defaults.date_to]);
  });
  it("toStored, expandFilter and sanitizeFilter round-trip stably (idempotent)", () => {
    for (const f of [
      { ...defaults },
      { ...defaults, date_from: "2026-07-01", store: "ABD" },
      { ...defaults, date_to: "2026-07-31", region: "R1", cluster: "BR1" },
      { ...defaults, date_from: "2026-07-01", date_to: "2026-07-31" },
    ]) {
      const stored = toStored(f, defaults);
      const once = sanitizeFilter(stored, facts, defaults);
      expect(once).toEqual(f);
      expect(toStored(once, defaults)).toEqual(stored);
      expect(sanitizeFilter(toStored(once, defaults), facts, defaults)).toEqual(once);
    }
  });
  it("an unknown store, region or cluster becomes all", () => {
    const out = sanitizeFilter({ ...chosen, store: "ZZZ", region: "R9", cluster: "BR9" }, facts, defaults);
    expect([out.store, out.region, out.cluster]).toEqual(["", "", ""]);
  });
  it("something that is not an object falls back to the defaults", () => {
    expect(sanitizeFilter(null, facts, defaults)).toEqual(defaults);
    expect(sanitizeFilter("x", facts, defaults)).toEqual(defaults);
  });
});

describe("sameFilter", () => {
  it("ignores the run and treats empty dates as the defaults", () => {
    expect(sameFilter({ ...defaults, run_id: "3" }, defaults, defaults)).toBe(true);
    expect(sameFilter({ date_from: "", date_to: "", store: "", region: "", cluster: "" }, defaults, defaults)).toBe(true);
    expect(sameFilter({ ...defaults, store: "ABD" }, { ...defaults, store: "ABD", run_id: "9" }, defaults)).toBe(true);
  });
  it("differs on any chosen field", () => {
    expect(sameFilter({ ...defaults, date_from: "2026-07-01" }, defaults, defaults)).toBe(false);
    expect(sameFilter({ ...defaults, store: "ABD" }, defaults, defaults)).toBe(false);
    expect(sameFilter({ ...defaults, cluster: "BR1" }, defaults, defaults)).toBe(false);
  });
});

describe("scrollFallback (restore window expired)", () => {
  it("goes as far as the page reaches, never past the remembered position", () => {
    expect(scrollFallback(800, 900, 700)).toBe(200);
    expect(scrollFallback(800, 2000, 700)).toBe(800);
  });
  it("nothing saved, or a page shorter than the window, is the top", () => {
    expect(scrollFallback(0, 2000, 700)).toBe(0);
    expect(scrollFallback(500, 600, 700)).toBe(0);
    expect(scrollFallback(Number.NaN, 2000, 700)).toBe(0);
  });
});

describe("hydrateFilter (once, at open)", () => {
  const KEY = "workspace.filter";
  it("rewrites a filter saved by an earlier build: drops the run and a frozen default date", () => {
    const s = createUiStore();
    s.set(KEY, { run_id: "6", date_from: "2026-04-01", date_to: "2026-11-24", store: "ABD", region: "", cluster: "" });
    hydrateFilter(s, KEY, facts, defaults);
    expect(s.get(KEY, null)).toEqual({ date_from: "", date_to: "", store: "ABD", region: "", cluster: "" });
  });
  it("keeps an explicit start with a default end across the open", () => {
    const s = createUiStore();
    const saved = { date_from: "2026-07-01", date_to: "", store: "", region: "", cluster: "" };
    s.set(KEY, saved);
    hydrateFilter(s, KEY, facts, defaults);
    expect(s.get(KEY, null)).toEqual(saved);
  });
  it("leaves a clean saved filter, and an empty store, alone", () => {
    const s = createUiStore();
    hydrateFilter(s, KEY, facts, defaults);
    expect(s.get(KEY, null)).toBeNull();
    const clean = { date_from: "2026-07-01", date_to: "2026-07-31", store: "", region: "", cluster: "" };
    s.set(KEY, clean);
    hydrateFilter(s, KEY, facts, defaults);
    expect(s.get(KEY, null)).toEqual(clean);
  });
});
