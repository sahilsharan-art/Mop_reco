import { describe, expect, it } from "bun:test";
import { addIds, changedSince, scrollTarget, toggleId } from "../src/lib/uiState";
import { sanitizeFilter, type BootstrapFacts, type FilterShape } from "../src/lib/workspaceFilter";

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

const defaults: FilterShape = { run_id: "7", date_from: "2026-04-01", date_to: "2026-11-24", store: "", region: "", cluster: "" };
const facts: BootstrapFacts = {
  run_id: 7,
  date_from: "2026-04-01",
  date_to: "2026-11-24",
  runs: [{ id: 7 }, { id: 6 }],
  stores: ["ABD", "AGT"],
  hierarchy: {
    has_any: true,
    stores: [
      { store: "ABD", region: "R1", cluster: "BR1" },
      { store: "AGT", region: "R2", cluster: "BR2" },
    ],
  },
};

describe("sanitizeFilter", () => {
  it("keeps a valid remembered filter", () => {
    const f = { run_id: "7", date_from: "2026-07-01", date_to: "2026-07-31", store: "ABD", region: "R1", cluster: "BR1" };
    expect(sanitizeFilter(f, facts, defaults)).toEqual(f);
  });
  it("a run the server no longer lists falls back to the default run", () => {
    expect(sanitizeFilter({ ...defaults, run_id: "99" }, facts, defaults).run_id).toBe("7");
    expect(sanitizeFilter({ ...defaults, run_id: "" }, facts, defaults).run_id).toBe("7");
  });
  it("an older listed run is kept", () => {
    expect(sanitizeFilter({ ...defaults, run_id: "6" }, facts, defaults).run_id).toBe("6");
  });
  it("dates outside the latest run's range fall back to the default dates", () => {
    const out = sanitizeFilter({ ...defaults, date_from: "2026-01-01", date_to: "2026-07-31" }, facts, defaults);
    expect([out.date_from, out.date_to]).toEqual([defaults.date_from, defaults.date_to]);
  });
  it("both dates empty (the whole range of the run) is kept; one empty, reversed or garbled falls back", () => {
    expect(sanitizeFilter({ ...defaults, date_from: "", date_to: "" }, facts, defaults).date_from).toBe("");
    expect(sanitizeFilter({ ...defaults, date_from: "2026-07-01", date_to: "" }, facts, defaults).date_from).toBe(defaults.date_from);
    expect(sanitizeFilter({ ...defaults, date_from: "2026-08-01", date_to: "2026-07-01" }, facts, defaults).date_from).toBe(defaults.date_from);
    expect(sanitizeFilter({ ...defaults, date_from: "garbage", date_to: "2026-07-01" }, facts, defaults).date_to).toBe(defaults.date_to);
  });
  it("an unknown store, region or cluster becomes all", () => {
    const out = sanitizeFilter({ ...defaults, store: "ZZZ", region: "R9", cluster: "BR9" }, facts, defaults);
    expect([out.store, out.region, out.cluster]).toEqual(["", "", ""]);
  });
  it("something that is not an object falls back to the defaults", () => {
    expect(sanitizeFilter(null, facts, defaults)).toBe(defaults);
    expect(sanitizeFilter("x", facts, defaults)).toBe(defaults);
  });
});
