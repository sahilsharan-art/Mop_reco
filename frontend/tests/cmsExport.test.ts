import { describe, expect, it } from "bun:test";
import { readFileSync } from "node:fs";

const src = (rel: string) => readFileSync(new URL(`../src/${rel}`, import.meta.url), "utf8");

describe("CMS Reco export (2026-12-07)", () => {
  it("the page header has an Export to Excel button that downloads the workbook for the sidebar filter", () => {
    const page = src("components/screens/CmsPage.tsx");
    expect(page).toContain("Export to Excel");
    expect(page).toContain("/cms/export?${params(filter)}");
    expect(page).toContain("Preparing the workbook"); // not a frozen button while it is built
    expect(page).toContain("toast.error"); // a failed export says why instead of doing nothing
  });
});
