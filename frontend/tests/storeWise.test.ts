import { describe, expect, test } from "bun:test";
import { ageTone, agingOf, filterStores, maxValues, sortStores, totalsOf, type StoreRow } from "../src/lib/storeWise";

const TYPES = ["open_bill", "high_float", "cms_not_done"];
const rows: StoreRow[] = [
  { store: "ABD", cells: [[2, 5085], [0, 0], [0, 0]] },
  { store: "ALC", cells: [[8, 12883], [193, 29632220], [0, 0]] },
  { store: "AGT", cells: [[1, 405], [12, 275960], [1, 58975]] },
  { store: "ANM", cells: [[1, 907], [0, 0], [3, 330836]] },
];

describe("filterStores", () => {
  test("a chip keeps the stores with at least one ticket of that type", () => {
    expect(filterStores(rows, TYPES, "high_float", "").map((r) => r.store)).toEqual(["ALC", "AGT"]);
    expect(filterStores(rows, TYPES, "cms_not_done", "").map((r) => r.store)).toEqual(["AGT", "ANM"]);
    expect(filterStores(rows, TYPES, "all", "").length).toBe(4);
  });
  test("the search is a case-insensitive part of the store code and combines with a chip", () => {
    expect(filterStores(rows, TYPES, "all", " a").length).toBe(4);
    expect(filterStores(rows, TYPES, "all", "gt").map((r) => r.store)).toEqual(["AGT"]);
    expect(filterStores(rows, TYPES, "high_float", "a").map((r) => r.store)).toEqual(["ALC", "AGT"]);
  });
  test("an unknown chip type matches nothing rather than everything", () => {
    expect(filterStores(rows, ["open_bill"], "high_float", "")).toEqual([]);
  });
});

describe("sortStores", () => {
  test("by value, high to low, and low to high", () => {
    expect(sortStores(rows, "v1", true).map((r) => r.store)).toEqual(["ALC", "AGT", "ABD", "ANM"]);
    expect(sortStores(rows, "v1", false).map((r) => r.store)).toEqual(["ABD", "ANM", "AGT", "ALC"]);
  });
  test("ties break by store code whatever the input order", () => {
    const a = sortStores(rows, "v1", true).map((r) => r.store);
    const b = sortStores([...rows].reverse(), "v1", true).map((r) => r.store);
    expect(a).toEqual(b);
  });
  test("by tickets and by store code", () => {
    expect(sortStores(rows, "n2", true)[0].store).toBe("ANM");
    expect(sortStores(rows, "store", false).map((r) => r.store)).toEqual(["ABD", "AGT", "ALC", "ANM"]);
  });
  test("does not change the rows it was given", () => {
    const before = rows.map((r) => r.store);
    sortStores(rows, "v0", true);
    expect(rows.map((r) => r.store)).toEqual(before);
  });
});

describe("totals", () => {
  test("totalsOf adds tickets and values per group", () => {
    expect(totalsOf(rows, 3)).toEqual([[12, 19280], [205, 29908180], [4, 389811]]);
  });
  test("maxValues are taken over all rows and are never zero", () => {
    expect(maxValues(rows, 3)).toEqual([12883, 29632220, 330836]);
    expect(maxValues([], 2)).toEqual([1, 1]);
  });
});

describe("aging", () => {
  const aged: StoreRow[] = [
    { store: "AAA", cells: [[1, 1]], aging: { oldest: 40, buckets: [0, 0, 1] } },
    { store: "BBB", cells: [[2, 2]], aging: { oldest: 5, buckets: [2, 0, 0] } },
    { store: "CCC", cells: [[1, 1]], aging: { oldest: 12, buckets: [0, 1, 0] } },
  ];
  test("sorting by the oldest ticket", () => {
    expect(sortStores(aged, "old", true).map((r) => r.store)).toEqual(["AAA", "CCC", "BBB"]);
    expect(sortStores(aged, "old", false).map((r) => r.store)).toEqual(["BBB", "CCC", "AAA"]);
  });
  test("a row without aging sorts as zero rather than breaking", () => {
    expect(sortStores([...aged, { store: "DDD", cells: [[1, 1]] }], "old", false)[0].store).toBe("DDD");
  });
  test("agingOf takes the oldest and adds the buckets", () => {
    expect(agingOf(aged, 3)).toEqual({ oldest: 40, buckets: [2, 1, 1] });
    expect(agingOf([], 3)).toEqual({ oldest: 0, buckets: [0, 0, 0] });
  });
  test("tone follows the 7 and 30 day limits", () => {
    expect([0, 7, 8, 30, 31].map(ageTone)).toEqual(["fresh", "fresh", "aging", "aging", "old"]);
  });
});
