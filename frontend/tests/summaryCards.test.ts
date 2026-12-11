import { describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { floorReceivable, formatBadge, exposureView, EXPOSURE_SIZES, EXPOSURE_COLUMNS } from "../src/lib/summaryCards";

const SRC = join(import.meta.dir, "..", "src");
const read = (rel: string) => readFileSync(join(SRC, rel), "utf8");

describe("formatBadge", () => {
  const table: [number, string][] = [
    [0, ""],
    [-3, ""],
    [1, "1"],
    [3, "3"],
    [999, "999"],
    [1000, "1k"],
    [6351, "6.3k"],
    [12400, "12.4k"],
    [999999, "999.9k"],
    [1000000, "1M"],
    [1250000, "1.3M"],
  ];
  for (const [n, out] of table) it(`${n} -> "${out}"`, () => expect(formatBadge(n)).toBe(out));
  it("a missing or non-numeric count shows nothing", () => {
    expect(formatBadge(undefined)).toBe("");
    expect(formatBadge(Number.NaN)).toBe("");
  });
});

describe("floorReceivable (CLAUDE.md 6.9d: a cash receivable is never shown negative)", () => {
  it("returns 0 for a negative value", () => {
    expect(floorReceivable(-0.0004)).toBe(0);
    expect(floorReceivable(-1234.5)).toBe(0);
  });
  it("keeps a positive value exactly and treats missing as 0", () => {
    expect(floorReceivable(5170000.25)).toBe(5170000.25);
    expect(floorReceivable(null)).toBe(0);
    expect(floorReceivable(undefined)).toBe(0);
    expect(floorReceivable("abc")).toBe(0);
  });
});

describe("exposureView (search, sort, page - presentation only)", () => {
  const rows = [
    { store: "ABD", total_sale: 500, cash_receivable: -20, closing_balance: 10 },
    { store: "AAC", total_sale: 900, cash_receivable: 5, closing_balance: -3 },
    { store: "ACT", total_sale: 100, cash_receivable: 0, closing_balance: 7 },
    { store: "AJL", total_sale: 700, cash_receivable: 9, closing_balance: 0 },
  ];
  it("the allowed page sizes are 10, 25, 50, 100", () => expect([...EXPOSURE_SIZES]).toEqual([10, 25, 50, 100]));
  it("the columns are the store exposure columns, in order", () =>
    expect([...EXPOSURE_COLUMNS]).toEqual(["store", "total_sale", "digital_sale", "digital_received", "digital_receivable", "cash_receivable", "closing_balance"]));
  it("searches by store code, case-insensitively, and reports the matched count", () => {
    expect(exposureView(rows, { search: "a", sort: "", size: 10, page: 0 }).total).toBe(4);
    expect(exposureView(rows, { search: "ac", sort: "", size: 10, page: 0 }).rows.map((r) => r.store)).toEqual(["AAC", "ACT"]);
    expect(exposureView(rows, { search: "zzz", sort: "", size: 10, page: 0 })).toMatchObject({ total: 0, from: 0, to: 0 });
  });
  it("sorts numerically ascending then descending; the receivable sorts by what is shown (floored)", () => {
    expect(exposureView(rows, { search: "", sort: "total_sale:desc", size: 10, page: 0 }).rows.map((r) => r.store)).toEqual(["AAC", "AJL", "ABD", "ACT"]);
    // ABD's -20 is shown as 0, so it ties with ACT and the store code orders them
    expect(exposureView(rows, { search: "", sort: "cash_receivable:asc", size: 10, page: 0 }).rows.map((r) => r.store)).toEqual(["ABD", "ACT", "AAC", "AJL"]);
    expect(exposureView(rows, { search: "", sort: "store:desc", size: 10, page: 0 }).rows.map((r) => r.store)).toEqual(["AJL", "ACT", "ABD", "AAC"]);
  });
  it("an unknown sort key is ignored (the order the server sent)", () => {
    expect(exposureView(rows, { search: "", sort: "nonsense:asc", size: 10, page: 0 }).rows.map((r) => r.store)).toEqual(["ABD", "AAC", "ACT", "AJL"]);
  });
  it("pages, labels a - b of n, and clamps a page past the end", () => {
    const many = Array.from({ length: 232 }, (_, i) => ({ store: `S${String(i).padStart(3, "0")}`, total_sale: i }));
    const first = exposureView(many, { search: "", sort: "", size: 25, page: 0 });
    expect([first.from, first.to, first.total, first.rows.length, first.pages]).toEqual([1, 25, 232, 25, 10]);
    const last = exposureView(many, { search: "", sort: "", size: 25, page: 99 });
    expect([last.page, last.from, last.to, last.rows.length]).toEqual([9, 226, 232, 7]);
  });
});

describe("StoreExposureCard source", () => {
  const t = read("components/screens/StoreExposureCard.tsx");
  it("remembers search, size, page under summary.exposure.*", () => {
    for (const k of ["summary.exposure.search", "summary.exposure.size", "summary.exposure.page"]) expect(t).toContain(`"${k}"`);
    expect(t).toContain("useUiState");
  });
  it("validates the remembered page size with pickAllowed", () => expect(t).toMatch(/pickAllowed\(\w+, EXPOSURE_SIZES, 25\)/));
  it("returns to page 1 on a filter change, using a remembered seen key", () => {
    expect(t).toMatch(/useResetOnChange\(JSON\.stringify\(filter\), \(\) => \w+\(0\), "summary\.exposure\.seenFilter"\)/);
  });
  it("floors the cash receivable and tints a positive closing balance", () => {
    expect(t).toContain("floorReceivable(");
    expect(t).toContain("exposure-pos");
  });
  it("has a search box, a size select, previous / next", () => {
    expect(t).toContain("Search store");
    expect(t).toContain("<select");
    expect(t).toContain("Previous page");
    expect(t).toContain("Next page");
  });
});

describe("CashPositionCard source", () => {
  const t = read("components/screens/CashPositionCard.tsx");
  it("carries the existing lines and their drill links", () => {
    for (const l of ["Opening balance", "Cash sale", "Cash deposit", "Cash handed over", "Cash credited by bank", "Closing Balance at Store", "Cash receivable"]) expect(t.toLowerCase()).toContain(l.toLowerCase());
    for (const k of ['cashPanel("opening"', 'cashPanel("deposit"', 'cashPanel("expense"', 'cashPanel("closing"', 'cashPanel("received"', 'cashPanel("receivable"', 'kind: "sale-dates"']) expect(t).toContain(k);
  });
  it("floors the receivable and keeps both mismatch alerts", () => {
    expect(t).toContain("floorReceivable(");
    expect(t).toContain("matches_receivable");
    expect(t).toContain("MISMATCH");
  });
  it("uses the teal card with a green closing bar and an amber receivable bar", () => {
    expect(t).toContain('tone="teal"');
    expect(t).toContain("cashpos-bar-green");
    expect(t).toContain("cashpos-bar-amber");
  });
  it("the old CashStatements block is gone from the Summary tables", () => {
    expect(read("components/screens/SummaryTables.tsx")).not.toContain("CashStatements");
  });
});

describe("Summary layout", () => {
  const view = read("components/screens/SummaryView.tsx");
  const tables = read("components/screens/SummaryTables.tsx");
  it("shows the Cash Position and Store Exposure cards in a second grid row", () => {
    expect(view).toContain("<CashPositionCard");
    expect(view).toContain("<StoreExposureCard");
    expect(view).not.toContain("<DataTable");
  });
  it("lists the matched-bills section inside the .dock grid, each as a card", () => {
    expect(tables).toContain('className="dock"');
    const dock = tables.slice(tables.indexOf('className="dock"'));
    expect(dock.indexOf("<ByDate")).toBe(-1);      // moved to Cash Position
    expect(dock.indexOf("<Matched")).toBeGreaterThan(-1);
    expect(dock.indexOf("<DataNotes")).toBe(-1);   // moved to Masters
    expect(tables.match(/<Collapsible[^>]*\bcard\b/g)?.length).toBe(1);
    expect(tables.match(/<Collapsible[^>]*icon=\{/g)?.length).toBe(1);
  });
  it("Collapsible takes an icon and a card look, and an open card spans the row", () => {
    const s = read("components/screens/shared.tsx");
    expect(s).toContain("icon?:");
    expect(s).toContain("card?:");
    expect(s).toContain("dock-card");
  });
});

describe("Workspace: Exceptions badge and filter bar", () => {
  const w = read("components/Workspace.tsx");
  it("reads open_exceptions through the query client with the strip's own path builder", () => {
    expect(w).toContain("exceptionStripPath(");
    expect(w).toContain("open_exceptions");
    expect(w).toContain("formatBadge(");
    expect(w).toContain("nav-badge");
  });
  it("keeps every filter control and its behaviour", () => {
    for (const k of ["Region filter", "Cluster filter", "Store filter", "From date", "To date", "Show amounts in crores", "Refresh data", "qc.invalidateQueries()", "setUnit(", "setDraft("]) expect(w).toContain(k);
  });
  it("styles the filter row as cards with a round refresh button", () => {
    expect(w).toContain("filter-card");
    expect(w).toContain("refresh-round");
  });
});
