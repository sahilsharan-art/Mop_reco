// Pure helpers behind the Summary cards (Cash Position, Store Exposure) and the Exceptions tab badge. No React, so they are unit-tested directly.
// Presentation only: nothing here changes a figure, it only chooses what is shown and in which order.

/** CLAUDE.md 6.9d: a cash receivable is never shown negative (a credit above its deposit is a Defect B data item, listed on the Float screen). */
export function floorReceivable(v: unknown): number {
  const n = Number(v ?? 0);
  return Number.isFinite(n) ? Math.max(0, n) : 0;
}

/** A count for the tab badge: nothing at 0, the plain number below 1,000, then 6.3k / 1.3M. Thousands are cut (not rounded up) so a badge never
 * claims more than there is; millions are rounded to one decimal. */
export function formatBadge(n: number | null | undefined): string {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return "";
  if (v < 1000) return String(Math.floor(v));
  if (v < 1_000_000) return `${Math.floor(v / 100) / 10}k`;
  return `${Math.round(v / 100_000) / 10}M`;
}

export const EXPOSURE_SIZES = [10, 25, 50, 100] as const;
export const EXPOSURE_DEFAULT_SIZE = 25;
export const EXPOSURE_COLUMNS = ["store", "total_sale", "digital_sale", "digital_received", "digital_receivable", "cash_receivable", "closing_balance"] as const;
export type ExposureColumn = (typeof EXPOSURE_COLUMNS)[number];

export interface ExposureState {
  search: string;
  /** "<column>:asc" or "<column>:desc"; "" (or an unknown column) keeps the order the server sent */
  sort: string;
  size: number;
  page: number;
}

export interface ExposureView<T> {
  rows: T[];
  /** rows after the search */
  total: number;
  /** 1-based first and last row shown ("1 - 25 of 232"); 0 and 0 when nothing matches */
  from: number;
  to: number;
  /** the page actually shown (a remembered page past the end is clamped) and the page count */
  page: number;
  pages: number;
}

const sortValue = (row: Record<string, unknown>, key: string): number | string =>
  key === "store" ? String(row[key] ?? "") : key === "cash_receivable" ? floorReceivable(row[key]) : Number(row[key] ?? 0);

/** Search by store code, sort, then page. The receivable sorts by what is shown (floored); ties keep store-code order. */
export function exposureView<T extends Record<string, unknown>>(rows: readonly T[], s: ExposureState): ExposureView<T> {
  const q = s.search.trim().toLowerCase();
  let out = q ? rows.filter((r) => String(r["store"] ?? "").toLowerCase().includes(q)) : [...rows];
  const [key, dir] = s.sort.split(":");
  if ((EXPOSURE_COLUMNS as readonly string[]).includes(key)) {
    const sign = dir === "desc" ? -1 : 1;
    out = out.sort((a, b) => {
      const av = sortValue(a, key);
      const bv = sortValue(b, key);
      const c = typeof av === "number" && typeof bv === "number" ? av - bv : String(av).localeCompare(String(bv));
      return c ? sign * c : String(a["store"] ?? "").localeCompare(String(b["store"] ?? ""));
    });
  }
  const size = Math.max(1, s.size);
  const total = out.length;
  const pages = Math.max(1, Math.ceil(total / size));
  const page = Math.min(Math.max(0, s.page), pages - 1);
  return {
    rows: out.slice(page * size, (page + 1) * size),
    total,
    from: total ? page * size + 1 : 0,
    to: Math.min((page + 1) * size, total),
    page,
    pages,
  };
}
