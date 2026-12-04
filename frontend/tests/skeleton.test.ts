import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const src = (p: string) => readFileSync(join(import.meta.dir, "..", "src", p), "utf8");
const SECTION_FILES = [
  "TaskDashboard.tsx",
  "TaskSummary.tsx",
  "SummaryTables.tsx",
  "FloatPage.tsx",
  "ExceptionPairing.tsx",
  "UploadsPage.tsx",
];

describe("skeleton placeholders", () => {
  test("ui.tsx exports Skeleton and SkeletonCards with a status role", () => {
    const ui = src("components/ui.tsx");
    expect(ui).toContain("export function Skeleton(");
    expect(ui).toContain("export function SkeletonCards(");
    expect(ui).toContain('className="skeleton"');
    expect(ui).toContain("skeleton-stack");
    expect(ui).toContain('role="status"');
  });

  test("the router waits 1200 ms before its pending view and no longer shows the full-area message", () => {
    const router = src("router.tsx");
    expect(router).toContain("defaultPendingMs:1200");
    expect(router).toContain("defaultPendingMinMs:300");
    expect(router).not.toContain("Reading the latest figures");
    expect(router).not.toContain("<h1>Loading");
    expect(router).toContain("SkeletonCards");
    expect(router).toContain('aria-live="polite"');
    expect(router).toContain("Loading the latest figures");
  });

  test("the scroll memory still recognises the router's pending view", () => {
    expect(src("lib/uiState.ts")).toContain("main.skeleton-page[role='status']");
    expect(src("router.tsx")).toContain('className="skeleton-page"');
  });

  for (const f of SECTION_FILES) {
    test(`${f} shows a skeleton, not a bare Reading paragraph`, () => {
      const s = src(`components/screens/${f}`);
      expect(s).not.toMatch(/<p className="muted">Reading[^<]*<\/p>/);
      expect(s).toMatch(/import \{[^}]*\bSkeleton(Cards)?\b[^}]*\} from "\.\.\/ui"/);
      expect(s).toMatch(/<Skeleton(Cards)? /);
    });
  }

  test("the drill panel keeps its long-period notice", () => {
    expect(src("components/Drill.tsx")).toContain("can take half a minute");
  });

  test("the shimmer is switched off under prefers-reduced-motion", () => {
    const css = src("styles.css");
    const at = css.indexOf("@media (prefers-reduced-motion: reduce)", css.indexOf(".skeleton {"));
    expect(at).toBeGreaterThan(-1);
    expect(css.slice(at, at + 200)).toContain("animation: none");
  });
});
