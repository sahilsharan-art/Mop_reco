import { describe, expect, it } from "bun:test";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { params, type Filter } from "../src/lib/api";
import { exceptionStripPath, taskTypesPath } from "../src/lib/paths";
import { screenQueries } from "../src/lib/prefetch";

const f: Filter = { run_id: "7", date_from: "2026-04-01", date_to: "2026-11-24", store: "ABD", region: "", cluster: "" };
const SRC = fileURLToPath(new URL("../src/", import.meta.url));
const read = (rel: string) => readFileSync(join(SRC, rel), "utf8");

describe("the exception strip read", () => {
  it("is built by the shared path builder with the filter", () => {
    expect(exceptionStripPath(f)).toBe(`/summary/exception-strip?${params(f)}`);
    expect(exceptionStripPath(f)).toContain("store=ABD");
  });
  it("is prefetched with the Summary (the same key the component reads)", () => {
    const keys = screenQueries("summary", f).map((q) => JSON.stringify(q.queryKey));
    expect(keys.some((k) => k.includes(exceptionStripPath(f)))).toBe(true);
    expect(keys.some((k) => k.includes(taskTypesPath(f)))).toBe(true);
  });
  it("is read through the path builder, never an inline string", () => {
    expect(read("components/screens/ExceptionStrip.tsx")).toContain("exceptionStripPath(");
    expect(read("components/screens/StoreTasksCard.tsx")).toContain("taskTypesPath(");
  });
});

describe("the Summary page layout", () => {
  const view = read("components/screens/SummaryView.tsx");
  it("no longer carries the three removed panels", () => {
    for (const gone of ["DashPanels", "Collection health", "Risk distribution", "Payment mix"]) expect(view).not.toContain(gone);
  });
  it("puts the Particulars and Store Tasks cards in the summary grid", () => {
    expect(view).toContain("summary-grid");
    expect(view).toContain("Particulars Reconciliation");
    expect(view).toContain("<StoreTasksCard");
    expect(view).toContain("<ExceptionStrip");
  });
  it("keeps every Particulars drill link", () => {
    for (const k of ["sale-dates", 'panel("collected"', 'panel("open-bills"', 'kind: "mdr"']) expect(view).toContain(k);
    expect(view).toContain("amount-link");
  });
  it("the strip says View Details and the tiles carry their three labels", () => {
    const strip = read("components/screens/ExceptionStrip.tsx");
    expect(strip).toContain("View Details");
    expect(strip).toContain("Cash Shortage / Excess");
    expect(strip).toContain("Bill Reconciliation Pending");
    expect(strip).toContain("Others");
    const tasks = read("components/screens/StoreTasksCard.tsx");
    for (const l of ["Open Bill", "CMS Not Done", "High Float", "open_bill", "cms_not_done", "high_float"]) expect(tasks).toContain(l);
  });
  it("the three strip categories are never added into one total (CLAUDE.md 6.9a)", () => {
    const strip = read("components/screens/ExceptionStrip.tsx");
    expect(strip).not.toMatch(/\+\s*d\.(bills_pending|others)/);
    expect(strip).not.toMatch(/at risk/i);
  });
  it("the Particulars pill follows the unit switch", () => {
    expect(view).toContain("useUnit(");
  });
});

describe("every relative import under screens/ resolves to a real export", () => {
  const dir = join(SRC, "components/screens");
  const files = readdirSync(dir).filter((n) => n.endsWith(".tsx") || n.endsWith(".ts"));
  const resolve = (from: string, spec: string) => {
    const base = join(dirname(from), spec);
    return [base + ".tsx", base + ".ts", join(base, "index.tsx"), join(base, "index.ts")].find((p) => existsSync(p));
  };
  const exportsOf = (text: string) => {
    const names = new Set<string>();
    for (const m of text.matchAll(/export\s+(?:default\s+)?(?:async\s+)?(?:function|const|let|class|type|interface|enum)\s+([A-Za-z0-9_$]+)/g)) names.add(m[1]);
    for (const m of text.matchAll(/export\s*\{([^}]*)\}/g)) for (const part of m[1].split(",")) { const n = part.trim().split(/\s+as\s+/).pop(); if (n) names.add(n); }
    return names;
  };
  for (const file of files) {
    it(file, () => {
      const path = join(dir, file);
      const text = readFileSync(path, "utf8");
      for (const m of text.matchAll(/import\s+(?:type\s+)?\{([^}]*)\}\s+from\s+"(\.[^"]*)"/g)) {
        const target = resolve(path, m[2]);
        expect(target, `${file}: ${m[2]} does not exist`).toBeDefined();
        const have = exportsOf(readFileSync(target as string, "utf8"));
        for (const raw of m[1].split(",")) {
          const name = raw.trim().replace(/^type\s+/, "").split(/\s+as\s+/)[0].trim();
          if (name) expect(have.has(name), `${file} imports ${name} from ${m[2]}, which does not export it`).toBe(true);
        }
      }
    });
  }
});
