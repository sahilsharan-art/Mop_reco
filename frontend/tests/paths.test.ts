import { describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";
import { params, type Filter } from "../src/lib/api";
import {
  EXCEPTIONS_DEFAULT_SORT, FLOAT_DEFAULT_VIEW, cmsPath, exceptionBillsPath, floatPath, matchingPath, refundsPath, screenPath, summaryByDatePath, summaryTablesPath, taskStoresPath, taskTypesPath,
} from "../src/lib/paths";

const f: Filter = { run_id: "7", date_from: "2026-04-01", date_to: "2026-11-24", store: "", region: "", cluster: "" };
const BASE = "run_id=7&date_from=2026-04-01&date_to=2026-11-24";
const source = (rel: string) => readFileSync(new URL(`../src/${rel}`, import.meta.url), "utf8");

describe("screenPath (the generic Screen's first-open read)", () => {
  it("summary and cash open at page 0, 50 rows, nothing else", () => {
    expect(screenPath("summary", f)).toBe(`/summary?${BASE}&offset=0&limit=50`);
    expect(screenPath("cash", f)).toBe(`/cash?${BASE}&offset=0&limit=50`);
  });
  it("tasks add the default sort and drop the empty search and status", () => {
    expect(screenPath("tasks", f)).toBe(`/tasks?${BASE}&offset=0&limit=10000&sort=Overdue+first%2C+oldest+due`);
  });
  it("tasks ask for every row (no pages), whatever page was remembered, and carry search, status, sort, type and task dates", () => {
    expect(screenPath("tasks", f, { page: 2, search: "ABD", status: "Open", sort: "Store" })).toBe(
      `/tasks?${BASE}&offset=0&limit=10000&search=ABD&status=Open&sort=Store`,
    );
  });
  it("tasks carry a type and a task date range", () => {
    expect(screenPath("tasks", f, { type: "high_float", dateFrom: "2026-07-01", dateTo: "2026-07-31" })).toBe(
      `/tasks?${BASE}&offset=0&limit=10000&sort=Overdue+first%2C+oldest+due&task_type=high_float&bdate_from=2026-07-01&bdate_to=2026-07-31`,
    );
  });
  it("the exceptions register defaults to amount, high to low", () => {
    expect(screenPath("exceptions", f)).toBe(`/exceptions?${params(f, { offset: 0, limit: 50, status: "", sort: "Amount (high to low)" })}`);
    expect(screenPath("exceptions", f)).toContain("sort=Amount+%28high+to+low%29");
  });
  it("masters and uploads", () => {
    expect(screenPath("masters", f, { master: "store" })).toBe("/masters/store");
    expect(screenPath("uploads", f)).toBe(`/uploads?${BASE}&offset=0&limit=50`);
  });
  it("a store filter is kept; an empty one is dropped", () => {
    expect(screenPath("summary", { ...f, store: "ABD" })).toContain("store=ABD");
    expect(screenPath("summary", f)).not.toContain("store=");
  });
});

describe("the other builders return exactly what the screens used to inline", () => {
  it("section reads", () => {
    expect(summaryTablesPath(f)).toBe(`/summary/tables?${params(f)}`);
    expect(summaryByDatePath(f)).toBe(`/summary/by-date?${params(f)}`);
    expect(taskTypesPath(f)).toBe(`/summary/task-types?${params(f)}`);
    expect(taskStoresPath(f)).toBe(`/summary/task-stores?${params(f)}`);
    expect(cmsPath(f)).toBe(`/cms?${params(f)}`);
    expect(refundsPath(f)).toBe(`/refunds?${params(f)}`);
  });
  it("float opens on the unremarked view", () => {
    expect(floatPath(f)).toBe(`/float?${BASE}&view=unremarked&offset=0&limit=50`);
    expect(floatPath(f, { view: "all", offset: 50 })).toBe(`/float?${BASE}&view=all&offset=50&limit=50`);
  });
  it("matching opens on the bills register", () => {
    expect(matchingPath(f)).toBe(`/matching?${BASE}&register=bills&search=&offset=0`);
    expect(matchingPath(f, { tab: "register", search: "a b", offset: 50 })).toBe(`/matching?${BASE}&register=manual&search=a%20b&offset=50`);
  });
  it("exception bills open at the amount sort", () => {
    expect(exceptionBillsPath(f)).toBe(`/exceptions/bills?${params(f, { status: "", sort: "Amount (high to low)", offset: 0, limit: 50 })}`);
    expect(exceptionBillsPath(f, { status: "open", sort: "Store", offset: 50 })).toBe(`/exceptions/bills?${params(f, { status: "open", sort: "Store", offset: 50, limit: 50 })}`);
  });
});

describe("one definition: the screens call the shared builders instead of inlining the path", () => {
  const uses: [string, string[]][] = [
    ["components/Screen.tsx", ["screenPath("]],
    ["components/screens/SummaryTables.tsx", ["summaryTablesPath("]],
    ["components/screens/ByDateSheet.tsx", ["summaryByDatePath("]],
    ["components/screens/TaskSummary.tsx", ["taskTypesPath("]],
    ["components/screens/TaskDashboard.tsx", ["taskTypesPath("]],
    ["components/screens/StoreWiseTable.tsx", ["taskStoresPath("]],
    ["components/screens/FloatPage.tsx", ["floatPath("]],
    ["components/screens/CmsPage.tsx", ["cmsPath("]],
    ["components/screens/RefundsPage.tsx", ["refundsPath("]],
    ["components/screens/MatchingPage.tsx", ["matchingPath("]],
    ["components/screens/ExceptionPairing.tsx", ["exceptionBillsPath("]],
  ];
  for (const [file, names] of uses) {
    it(`${file} uses ${names.join(", ")}`, () => {
      const text = source(file);
      expect(text).toContain('/lib/paths"');
      for (const n of names) expect(text).toContain(n);
    });
  }
  it("each screen opens on the default the prefetch assumes", () => {
    expect(EXCEPTIONS_DEFAULT_SORT).toBe("Amount (high to low)");
    expect(FLOAT_DEFAULT_VIEW).toBe("unremarked");
    const pairing = source("components/screens/ExceptionPairing.tsx");
    expect(pairing).toContain("`exceptions.${table}.sort`, EXCEPTIONS_DEFAULT_SORT)");
    expect(pairing).not.toContain("useState(SORTS[0])");
    expect(pairing).toContain("const SORTS = [EXCEPTIONS_DEFAULT_SORT");
    expect(source("components/screens/FloatPage.tsx")).toContain('"float.view", FLOAT_DEFAULT_VIEW)');
    expect(source("components/screens/MatchingPage.tsx")).toContain('const MATCHING_TABS = ["bills", "manual register"]');
  });
  it("no screen still inlines a prefetched path", () => {
    const inline: [string, string][] = [
      ["components/screens/SummaryTables.tsx", "`/summary/tables?"],
      ["components/screens/ByDateSheet.tsx", "`/summary/by-date?"],
      ["components/screens/TaskSummary.tsx", "`/summary/task-types?"],
      ["components/screens/TaskDashboard.tsx", "`/summary/task-types?"],
      ["components/screens/StoreWiseTable.tsx", "`/summary/task-stores?"],
      ["components/screens/FloatPage.tsx", "`/float?"],
      ["components/screens/CmsPage.tsx", "`/cms?"],
      ["components/screens/RefundsPage.tsx", "`/refunds?"],
      ["components/screens/MatchingPage.tsx", "`/matching?"],
      ["components/screens/ExceptionPairing.tsx", "`/exceptions/bills?"],
    ];
    for (const [file, text] of inline) expect(source(file)).not.toContain(text);
  });
});
