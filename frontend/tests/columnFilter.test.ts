import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { applyFilters, describeFilter, distinctValues, formatKey, isBlankAmount, matches, sortedKeys, valueKey, withFilter } from "../src/lib/columnFilter";

const rows = [
  { store: "ABD", deposit: 1000, closing: 0 },
  { store: "AGT", deposit: 0, closing: 250.5 },
  { store: "BIA", deposit: null, closing: -40 },
  { store: "BLA", deposit: 0.001, closing: 0 },
];

describe("blank amounts", () => {
  test("an empty cell and a nil amount are blank, a real amount is not", () => {
    expect([null, undefined, "", 0, 0.001, -0.004].every(isBlankAmount)).toBe(true);
    expect([1, -1, 0.01, "12.5"].some(isBlankAmount)).toBe(false);
  });
  test("Blanks and Non-blanks split the rows exactly", () => {
    const blank = applyFilters(rows, { deposit: { kind: "blank" } }).map((r) => r.store);
    const non = applyFilters(rows, { deposit: { kind: "nonblank" } }).map((r) => r.store);
    expect(blank).toEqual(["AGT", "BIA", "BLA"]);
    expect(non).toEqual(["ABD"]);
    expect(blank.length + non.length).toBe(rows.length);
  });
});

describe("number filters", () => {
  test("greater than, less than and equal to", () => {
    expect(applyFilters(rows, { closing: { kind: "gt", n: 100 } }).map((r) => r.store)).toEqual(["AGT"]);
    expect(applyFilters(rows, { closing: { kind: "lt", n: 0 } }).map((r) => r.store)).toEqual(["BIA"]);
    expect(applyFilters(rows, { closing: { kind: "eq", n: 250.5 } }).map((r) => r.store)).toEqual(["AGT"]);
  });
});

describe("Between", () => {
  test("is inclusive and does not care which bound is typed first", () => {
    expect(applyFilters(rows, { closing: { kind: "between", n: -50, n2: 0 } }).map((r) => r.store)).toEqual(["ABD", "BIA", "BLA"]);
    expect(applyFilters(rows, { closing: { kind: "between", n: 0, n2: -50 } }).map((r) => r.store)).toEqual(["ABD", "BIA", "BLA"]);
    expect(describeFilter({ kind: "between", n: 1, n2: 9 })).toBe("1 to 9");
  });
});

describe("the tick-list of an amount column", () => {
  test("keys are figures to the paisa, shown as full rupees with Indian grouping", () => {
    expect(valueKey(228399)).toBe("228399.00");
    expect(valueKey(-32000)).toBe("-32000.00");
    expect(valueKey(0)).toBe("0.00");
    expect(valueKey(-0.001)).toBe("0.00"); // never "-0.00"
    expect(valueKey(null)).toBe("");
    expect(formatKey("228399.00")).toBe("2,28,399.00");
    expect(formatKey("-32000.00")).toBe("-32,000.00");
    expect(formatKey("0.00")).toBe("0.00");
    expect(formatKey("")).toBe("(Blanks)");
    expect(formatKey("ABD")).toBe("ABD");
  });
  test("distinct keys are listed smallest to largest, blank first; stores A to Z", () => {
    const keys = distinctValues(rows, "closing");
    expect(sortedKeys(keys, true)).toEqual(["-40.00", "0.00", "250.50"]);
    expect(sortedKeys(distinctValues(rows, "deposit"), true)).toEqual(["", "0.00", "1000.00"]);
    expect(sortedKeys(["BLA", "ABD", "AGT"], false)).toEqual(["ABD", "AGT", "BLA"]);
  });
  test("ticking amounts keeps exactly the rows whose figure was ticked", () => {
    expect(applyFilters(rows, { closing: { kind: "values", values: ["0.00", "-40.00"] } }).map((r) => r.store)).toEqual(["ABD", "BIA", "BLA"]);
  });
});

describe("filters on several columns", () => {
  test("are ANDed, and `except` leaves a column out for its own list", () => {
    const f = { deposit: { kind: "blank" }, closing: { kind: "nonblank" } } as const;
    expect(applyFilters(rows, f).map((r) => r.store)).toEqual(["AGT", "BIA"]);
    expect(applyFilters(rows, f, "closing").map((r) => r.store)).toEqual(["AGT", "BIA", "BLA"]);
  });
  test("a tick-list keeps only the ticked values", () => {
    expect(applyFilters(rows, { store: { kind: "values", values: ["ABD", "BLA"] } }).map((r) => r.store)).toEqual(["ABD", "BLA"]);
    expect(applyFilters(rows, { store: { kind: "values", values: [] } })).toEqual([]);
  });
  test("with no filter every row passes and the input is not changed", () => {
    expect(applyFilters(rows, {})).toEqual(rows);
  });
});

describe("helpers", () => {
  test("withFilter sets and clears one column without touching the rest", () => {
    const a = withFilter({}, "deposit", { kind: "blank" });
    const b = withFilter(a, "closing", { kind: "gt", n: 1 });
    expect(Object.keys(b)).toEqual(["deposit", "closing"]);
    expect(Object.keys(withFilter(b, "deposit", null))).toEqual(["closing"]);
    expect(Object.keys(a)).toEqual(["deposit"]);
  });
  test("distinct values keep first-seen order, and matches reads a value filter", () => {
    expect(distinctValues([{ s: "B" }, { s: "A" }, { s: "B" }], "s")).toEqual(["B", "A"]);
    expect(matches("A", { kind: "values", values: ["A"] })).toBe(true);
    expect(describeFilter({ kind: "blank" })).toBe("Blanks");
  });
});

describe("the CMS by-store table", () => {
  test("every heading carries a filter and the page remembers them", () => {
    const v = readFileSync(new URL("../src/components/screens/CmsStoreView.tsx", import.meta.url), "utf8");
    expect(v).toContain("<ColumnFilterMenu");
    expect(v).toContain('"cms.stores.filters"');
    expect(v).toContain("applyFilters(data?.rows ?? [], filters)");
    // the menu's Sort entries move the table's own sort state, not a second one
    expect(v).toContain("setSortKey(key)");
    expect(v).toContain("setDesc(d)");
  });
});

describe("the Excel-style menu", () => {
  const m = readFileSync(new URL("../src/components/ColumnFilterMenu.tsx", import.meta.url), "utf8");
  test("has the entries of Excel's dropdown, and applies on OK, not on every click", () => {
    for (const t of ["Sort Smallest to Largest", "Sort Largest to Smallest", "Clear Filter From", "Number Filters", "Between…", "Blanks (nil amount)", "(Select All", "OK", "Cancel"]) {
      expect(m).toContain(t);
    }
    expect(m).toContain("onApply(built)"); // the tick-list / number filter reaches the page only through OK
  });
});

describe("the CMS wide grid (generic DataTable, opt-in)", () => {
  const t = readFileSync(new URL("../src/components/DataTable.tsx", import.meta.url), "utf8");
  const p = readFileSync(new URL("../src/components/screens/CmsPage.tsx", import.meta.url), "utf8");
  test("the table filters only when a page opts in, and builds a column's list only when its menu opens", () => {
    expect(t).toContain("const filterable = columnFilters !== undefined && onColumnFiltersChange !== undefined");
    expect(t).toContain("values={() => sortedKeys(distinctValues(applyFilters(rows, activeFilters, key), key), i !== 0)}");
    expect(t).toContain("{filterable ? (");
  });
  test("the wide grid keeps its filters under its own key and no other tab passes any", () => {
    expect(p).toContain('"cms.wide.filters"');
    expect(p).toContain('columnFilters={tab === "wide grid" ? wideFilters : undefined}');
    for (const f of ["BulkAccept", "BulkUpload", "ExceptionsPage", "MastersPage", "MatchingPage", "RefundsPage", "RunsPage"]) {
      expect(readFileSync(new URL(`../src/components/screens/${f}.tsx`, import.meta.url), "utf8")).not.toContain("columnFilters");
    }
  });
  test("the menu takes a list or a function that is called when it opens", () => {
    const m = readFileSync(new URL("../src/components/ColumnFilterMenu.tsx", import.meta.url), "utf8");
    expect(m).toContain("values: string[] | (() => string[])");
    expect(m).toContain('typeof valuesIn === "function" ? valuesIn() : null');
  });
});

describe("the CMS date wise tab", () => {
  const v = readFileSync(new URL("../src/components/screens/CmsDayView.tsx", import.meta.url), "utf8");
  const p = readFileSync(new URL("../src/components/screens/CmsPage.tsx", import.meta.url), "utf8");
  test("is a tab, reads one deposit date and shows the filterable CMS Reco table", () => {
    expect(p).toContain('"date wise"');
    expect(p).toContain("<CmsDayView />");
    expect(v).toContain("/cms/day?");
    expect(v).toContain('type="date"');
    expect(v).toContain('"cms.day.filters"');
    expect(v).toContain("columnFilters={filters}");
    for (const l of ["STORE NAME", "Opening", "Deposit", "CMS (Same Day)", "CMS (Next Day)", "Closing"]) expect(v).toContain(`"${l}"`);
  });
});

test("the CMS tab names are shown in capitals while the stored tab keys stay as they are", () => {
  const p = readFileSync(new URL("../src/components/screens/CmsPage.tsx", import.meta.url), "utf8");
  expect(p).toContain("{t.toUpperCase()}");
  expect(p).toContain('variant={tab === t ? "primary" : "secondary"}');
});

test("the Float tab shows exact rupees, not the Crore form, whatever the header switch says", () => {
  const f = readFileSync(new URL("../src/components/screens/FloatPage.tsx", import.meta.url), "utf8");
  expect(f).toContain('const money = (v: unknown) => (typeof v === "number" ? fullRupees(v) : "—");');
  expect(f).not.toMatch(/import \{[^}]*money[^}]*\} from "..\/..\/lib\/api"/);
  expect(f).toContain('cell: (r) => money(r["float_threshold"])');
});

test("the Float register shows a dash, not a figure, on a day with no deposit", () => {
  const f = readFileSync(new URL("../src/components/screens/FloatPage.tsx", import.meta.url), "utf8");
  expect(f).toContain('r["float_applies"] === false');
  expect(f).toContain("No cash deposit this day, so no float is calculated");
});

test("the Float register loads the next rows as the person scrolls, and marks high float quietly", () => {
  const f = readFileSync(new URL("../src/components/screens/FloatPage.tsx", import.meta.url), "utf8");
  const s = readFileSync(new URL("../src/components/screens/shared.tsx", import.meta.url), "utf8");
  expect(f).toContain("<LoadMore");
  expect(f).toContain("const MORE_ROWS = 200;");
  expect(f).not.toContain("<Pager");
  expect(f).toContain('"float.chunks"');
  expect(f).toContain("all ${n0(data.total)} rows".replace("all ", "All "));
  // a marker after the last row asks for more only while rows remain, nothing is loading and no load failed
  expect(f).toContain("disabled={allLoaded || loading || failed}");
  expect(s).toContain("new IntersectionObserver");
  expect(f).toContain('<span className="float-yes">Yes</span>');
  expect(f).not.toContain('<Pill tone="danger">Yes</Pill>');
});

test("the Store Task store-wise table has no Ticket mix column", () => {
  const t = readFileSync(new URL("../src/components/screens/StoreWiseTable.tsx", import.meta.url), "utf8");
  expect(t).not.toContain("Ticket mix");
  expect(t).toContain("const span = 1 + (data?.groups.length ?? 0) * 2");
  // the per-row mix bar is gone; the aging bar (a different component) stays
  expect(t).not.toContain("aria-label={r.cells.map");
  expect(t).toContain("AgingBar");
});

test("the Cash Position store table shows exact rupees whatever the Rs / Cr switch says", () => {
  const s = readFileSync(new URL("../src/components/Screen.tsx", import.meta.url), "utf8");
  const a = readFileSync(new URL("../src/lib/api.ts", import.meta.url), "utf8");
  expect(a).toContain("export function displayExact");
  expect(s).toContain('(kind === "cash" ? displayExact : displayCr2)(shown(key, row[key]), key)');
  expect(s).toContain('(kind === "cash" ? displayExact : displayCr2)(tot, key)');
});

test("the Cash Position by-date sheet shows exact rupees whatever the Rs / Cr switch says", () => {
  const b = readFileSync(new URL("../src/components/screens/ByDateSheet.tsx", import.meta.url), "utf8");
  expect(b).toContain('const money = (v: unknown) => (typeof v === "number" ? fullRupees(v) : "—");');
  expect(b).not.toMatch(/import \{[^}]*\bmoney\b[^}]*\} from "..\/..\/lib\/api"/);
});

test("the Float register has no Cash received column", () => {
  const f = readFileSync(new URL("../src/components/screens/FloatPage.tsx", import.meta.url), "utf8");
  expect(f).not.toContain('title: "Cash received"');
  expect(f).toContain('title: "Closing balance"');
});

test("the filled-table upload says 'no row can be applied' for a bills file, not the all-or-nothing wording", () => {
  const u = readFileSync(new URL("../src/components/screens/TableUpload.tsx", import.meta.url), "utf8");
  expect(u).toContain("No row of this file can be applied, so nothing was written.");
  expect(u).toContain("Nothing can be applied while any row is rejected. Correct the file and check it again."); // still the transactions file
});

test("the filled-table upload offers the blank template, from the route that serves it", () => {
  const u = readFileSync(new URL("../src/components/screens/TableUpload.tsx", import.meta.url), "utf8");
  expect(u).toContain("Download the blank template");
  expect(u).toContain("`/exceptions/${kind}/template`");
});
