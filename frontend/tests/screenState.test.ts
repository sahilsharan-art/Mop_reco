// Task 7b: each screen keeps its tab, filters, page and open sections through useUiState / useUiSet. The hooks themselves are proved in uiState.test.ts;
// these are source checks that every screen is wired to them with the agreed keys, validates what it reads back, and seeds the defaults the prefetcher assumes.
import { describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";
import { EXCEPTIONS_DEFAULT_SORT, FLOAT_DEFAULT_VIEW, exceptionBillsPath, floatPath, matchingPath } from "../src/lib/paths";
import type { Filter } from "../src/lib/api";

const src = (rel: string) => readFileSync(new URL(`../src/components/${rel}`, import.meta.url), "utf8").replace(/\r\n/g, "\n");
const f: Filter = { run_id: "7", date_from: "2026-04-01", date_to: "2026-11-24", store: "", region: "", cluster: "" };

const imports = (text: string, names: string[]) => {
  const m = /import \{([^}]*)\} from "\.\.\/\.\.\/lib\/uiState";/.exec(text);
  expect(m).not.toBeNull();
  const got = (m?.[1] ?? "").split(",").map((x) => x.trim());
  for (const n of names) expect(got).toContain(n);
};
const key = (text: string, k: string) => expect(text).toContain(`"${k}"`);
const noLocal = (text: string, field: string) => expect(text).not.toMatch(new RegExp(`const \\[${field}, set\\w+\\] = useState\\(`));

describe("Exceptions page", () => {
  const t = src("screens/ExceptionsPage.tsx");
  it("remembers the tab and the parked-bills page, validates the tab, resets the page only on a change", () => {
    imports(t, ["useUiState", "useResetOnChange", "pickAllowed"]);
    key(t, "exceptions.tab");
    key(t, "exceptions.offset");
    key(t, "exceptions.seenFilter");
    expect(t).toMatch(/pickAllowed\(storedTab, TABS\.map/);
    expect(t).toMatch(/useResetOnChange\(JSON\.stringify\(filter\), \(\) => setOffset\(0\), "exceptions\.seenFilter"\)/);
    noLocal(t, "tab");
    noLocal(t, "offset");
  });
  it("the default tab is the Exception bills one the prefetcher warms", () => {
    expect(t).toMatch(/useUiState<Tab>\("exceptions\.tab", "bills"\)/);
    expect(exceptionBillsPath(f)).toContain("/exceptions/bills?");
  });
});

describe("Exception bills and transactions tables", () => {
  const t = src("screens/ExceptionPairing.tsx");
  it("each table remembers status, sort and page under its own keys", () => {
    imports(t, ["useUiState", "useResetOnChange", "pickAllowed"]);
    expect(t).toContain("`exceptions.${table}.status`");
    expect(t).toContain("`exceptions.${table}.sort`");
    key(t, "exceptions.bills.offset");
    key(t, "exceptions.txns.offset");
    key(t, "exceptions.bills.secondOpen");
    expect(t).toContain('useTableChoice("bills")');
    expect(t).toContain('useTableChoice("txns")');
  });
  it("a remembered status or sort the selects no longer offer falls back to the default", () => {
    expect(t).toMatch(/pickAllowed\(storedStatus, STATUS_KEYS, ""\)/);
    expect(t).toMatch(/pickAllowed\(storedSort, SORTS, EXCEPTIONS_DEFAULT_SORT\)/);
    expect(t).toMatch(/const STATUS_KEYS = STATUS_LABEL\.map/);
  });
  it("the seeded defaults are the ones the prefetch assumes (status empty, the default sort)", () => {
    expect(t).toMatch(/useUiState<string>\(`exceptions\.\$\{table\}\.status`, ""\)/);
    expect(t).toMatch(/useUiState<string>\(`exceptions\.\$\{table\}\.sort`, EXCEPTIONS_DEFAULT_SORT\)/);
    expect(exceptionBillsPath(f, { sort: EXCEPTIONS_DEFAULT_SORT })).toBe(exceptionBillsPath(f));
  });
  it("each page resets only on a change, with its own remembered seen value", () => {
    expect(t).toMatch(/useResetOnChange\(`\$\{filterKey\}\|\$\{status\}\|\$\{sort\}`, \(\) => \{\n {4}setOffset\(0\);\n {4}setEdits\(\{\}\);\n {2}\}, "exceptions\.bills\.seenFilter"\)/);
    expect(t).toMatch(/useResetOnChange\(`\$\{filterKey\}\|\$\{status\}\|\$\{sort\}`, \(\) => \{\n {4}setOffset\(0\);\n {4}setBill\(\{\}\);\n {2}\}, "exceptions\.txns\.seenFilter"\)/);
    expect(t).not.toMatch(/useEffect\(/);
  });
  it("typed drafts, busy flags and open records stay local", () => {
    expect(t).toMatch(/const \[edits, setEdits\] = useState/);
    expect(t).toMatch(/const \[busyKey, setBusyKey\] = useState/);
    expect(t).toMatch(/const \[remark, setRemark\] = useState/);
  });
});

describe("Float page", () => {
  const t = src("screens/FloatPage.tsx");
  it("remembers the view, the page and both open sections", () => {
    imports(t, ["useUiState", "useResetOnChange", "pickAllowed"]);
    for (const k of ["float.view", "float.offset", "float.negOpen", "float.dqOpen", "float.seenFilter"]) key(t, k);
    noLocal(t, "view");
    noLocal(t, "negOpen");
    noLocal(t, "dqOpen");
  });
  it("validates the view and seeds the default the prefetch assumes", () => {
    expect(t).toMatch(/pickAllowed\(storedView, VIEWS\.map\(\(\[key\]\) => key\), FLOAT_DEFAULT_VIEW\)/);
    expect(t).toMatch(/useUiState<string>\("float\.view", FLOAT_DEFAULT_VIEW\)/);
    expect(floatPath(f)).toContain(`view=${FLOAT_DEFAULT_VIEW}`);
  });
  it("the page resets only on a change of the filter or the view", () => {
    expect(t).toMatch(/useResetOnChange\(`\$\{filterKey\}\|\$\{view\}`, \(\) => setOffset\(0\), "float\.seenFilter"\)/);
    expect(t).not.toMatch(/useEffect\(/);
  });
});

describe("CMS page", () => {
  const t = src("screens/CmsPage.tsx");
  it("remembers the tab and validates it against the tab list", () => {
    imports(t, ["useUiState", "pickAllowed"]);
    key(t, "cms.tab");
    expect(t).toMatch(/const CMS_TABS = \["deposit chain", "override history", "controls", "remarks"\]/);
    expect(t).toMatch(/useUiState<string>\("cms\.tab", CMS_TABS\[0\]\)/);
    expect(t).toMatch(/pickAllowed\(storedTab, CMS_TABS, CMS_TABS\[0\]\)/);
    expect(t).toContain("{CMS_TABS.map(");
  });
  it("the override form and the revert dialog stay local", () => {
    expect(t).toMatch(/const \[create, setCreate\] = useState\(false\)/);
    expect(t).toMatch(/const \[reverse, setReverse\] = useState/);
  });
});

describe("Matching page", () => {
  const t = src("screens/MatchingPage.tsx");
  it("remembers the register tab, the search text and the page", () => {
    imports(t, ["useUiState", "useResetOnChange", "pickAllowed"]);
    for (const k of ["matching.tab", "matching.search", "matching.offset", "matching.seenFilter"]) key(t, k);
    noLocal(t, "search");
    noLocal(t, "offset");
  });
  it("validates the tab, seeds the default the prefetch assumes, resets only on a change", () => {
    expect(t).toMatch(/const MATCHING_TABS = \["bills", "manual register"\]/);
    expect(t).toMatch(/pickAllowed\(storedTab, MATCHING_TABS, MATCHING_TABS\[0\]\)/);
    expect(matchingPath(f, { tab: "bills" })).toBe(matchingPath(f));
    expect(t).toMatch(/useResetOnChange\(`\$\{filterKey\}\|\$\{tab\}\|\$\{search\}`, \(\) => setOffset\(0\), "matching\.seenFilter"\)/);
  });
  it("the match dialog, the bulk dialogs and the open record stay local", () => {
    expect(t).toMatch(/const \[selected, setSelected\] = useState/);
    expect(t).toMatch(/const \[bulk, setBulk\] = useState\(false\)/);
    expect(t).toMatch(/const \[mode, setMode\] = useState\("single"\)/);
  });
});

describe("Refunds page", () => {
  const t = src("screens/RefundsPage.tsx");
  it("remembers the tab, validated against the tab list", () => {
    imports(t, ["useUiState", "pickAllowed"]);
    key(t, "refunds.tab");
    expect(t).toMatch(/const REFUND_TABS = \["refunds", "audit history"\]/);
    expect(t).toMatch(/pickAllowed\(storedTab, REFUND_TABS, REFUND_TABS\[0\]\)/);
    expect(t).toContain("{REFUND_TABS.map(");
  });
  it("the record form, the bulk dialog and the reverse dialog stay local", () => {
    expect(t).toMatch(/const \[bulk, setBulk\] = useState/);
    expect(t).toMatch(/const \[create, setCreate\] = useState\(false\)/);
  });
});

describe("Summary tables", () => {
  const t = src("screens/SummaryTables.tsx");
  it("remembers the open dates, the open sections and the matched-bills page", () => {
    imports(t, ["useUiState", "useUiSet", "useResetOnChange"]);
    for (const k of ["summary.openDates", "summary.section.byDate", "summary.section.matched", "summary.section.dataNotes", "summary.matched.offset", "summary.seenFilter"]) key(t, k);
    expect(t).toMatch(/useUiSet\("summary\.openDates"\)/);
    expect(t).toMatch(/useResetOnChange\(JSON\.stringify\(filter\), \(\) => setOffset\(0\), "summary\.seenFilter"\)/);
    expect(t).not.toMatch(/useState\(/);
  });
  it("each section's open state is kept under its key by the section itself, and read for the gated query under the same key", () => {
    expect(t).toContain('stateKey="summary.section.byDate"');
    expect(t).toContain('stateKey="summary.section.matched"');
    expect(t).toContain('stateKey="summary.section.dataNotes"');
    expect(t).toMatch(/useUiState<boolean>\("summary\.section\.byDate", false\)/);
    expect(t).toMatch(/useUiState<boolean>\("summary\.section\.matched", false\)/);
    expect(t).toMatch(/useUiState<boolean>\("summary\.section\.dataNotes", false\)/);
  });
  it("a remembered date that is not in the data renders nothing: rows are looked up in the set, never the other way round", () => {
    expect(t).toMatch(/const isOpen = openDates\.has\(d\)/);
  });
});

describe("Collapsible", () => {
  const t = src("screens/shared.tsx");
  it("keeps its old open / setOpen behaviour when stateKey is absent", () => {
    expect(t).toMatch(/const isOpen = stateKey \? kept : Boolean\(open\)/);
    expect(t).toMatch(/const toggleTo = stateKey \? setKept : \(setOpen \?\? \(\(\) => \{\}\)\)/);
    expect(t).toMatch(/open\?: boolean;\n {2}setOpen\?: \(v: boolean\) => void;\n {2}stateKey\?: string;/);
  });
  it("with a stateKey the state lives in the remembered UI state under that key", () => {
    expect(t).toMatch(/useUiState<boolean>\(stateKey \?\? "collapsible\.unkeyed", false\)/);
    expect(t).toContain('from "../../lib/uiState"');
  });
  it("callers that pass open + setOpen are unchanged", () => {
    for (const rel of ["screens/FloatPage.tsx", "screens/ExceptionPairing.tsx"]) expect(src(rel)).toMatch(/<Collapsible [^>]*open=\{\w+\} setOpen=\{\w+\}/);
  });
});

describe("Store Task summary", () => {
  const t = src("screens/TaskSummary.tsx");
  it("remembers the open task types", () => {
    imports(t, ["useUiSet"]);
    key(t, "tasks.openTypes");
    expect(t).toMatch(/useUiSet\("tasks\.openTypes"\)/);
    expect(t).toMatch(/const isOpen = openTypes\.has\(r\.type\)/);
    expect(t).not.toMatch(/useState\(/);
  });
});

describe("Uploads history and Masters", () => {
  const up = src("screens/UploadsPage.tsx");
  it("the upload history filters and page are remembered and validated; the compare section too", () => {
    imports(up, ["useUiState", "pickAllowed"]);
    for (const k of ["uploads.history.source", "uploads.history.month", "uploads.history.status", "uploads.history.offset", "uploads.compare.open"]) key(up, k);
    expect(up).toMatch(/pickAllowed\(storedSource, \["", \.\.\.sources\.map\(\(s\) => s\.key\)\], ""\)/);
    expect(up).toMatch(/pickAllowed\(storedMonth, \["", \.\.\.months\], ""\)/);
    expect(up).toMatch(/pickAllowed\(storedStatus, HISTORY_STATUSES, ""\)/);
    expect(up).toMatch(/const HISTORY_STATUSES = \["", "stored", "deleted"\]/);
  });
  it("the upload form's own choice, staged files and the withdraw dialog stay local", () => {
    expect(up).toMatch(/const \[files, setFiles\] = useState<Staged\[\]>/);
    expect(up).toMatch(/const \[withdraw, setWithdraw\] = useState/);
  });
  it("the chosen master is remembered, validated against the masters that exist, default the first", () => {
    const t = src("screens/MastersPage.tsx");
    imports(t, ["useUiState", "pickAllowed"]);
    key(t, "masters.name");
    expect(t).toMatch(/pickAllowed\(storedName, bootstrap\.masters\.map\(\(m\) => m\.key\), defaultName\)/);
    expect(t).toMatch(/const defaultName = bootstrap\.masters\[0\]\?\.key \?\? "store"/);
  });
});

describe("Screens left alone", () => {
  it("Runs keeps its run-range inputs, dialogs and busy flags local", () => {
    const runs = src("screens/RunsPage.tsx");
    expect(runs).not.toContain("lib/uiState");
    expect(runs).toMatch(/const \[lo, setLo\] = useState\(filter\.date_from\)/);
  });
});

// the defaults the screens seed are the constants the shared path builders and the prefetcher use
describe("seeded defaults equal the prefetch assumptions", () => {
  it("the exceptions default sort and the float default view are what the builders fall back to", () => {
    expect(exceptionBillsPath(f)).toBe(exceptionBillsPath(f, { status: "", sort: EXCEPTIONS_DEFAULT_SORT, offset: 0 }));
    expect(floatPath(f)).toBe(floatPath(f, { view: FLOAT_DEFAULT_VIEW, offset: 0 }));
  });
});
