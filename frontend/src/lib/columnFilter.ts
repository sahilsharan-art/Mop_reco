// Excel-style column filters for a table (2026-12-07). Pure: no React, no storage. A filter is plain JSON so a screen can keep it with useUiState.
//
//   amount columns:  Blanks (nil: empty, or zero to the paisa)  |  Non-blanks  |  Greater than  |  Less than  |  Equal to
//   text columns:    a tick-list of the values present (Excel's "Select all" list)
//
// "Blank" for an amount is a nil amount - an empty cell or 0.00 - because the tables in this app show a nil amount as 0.00, never as an empty cell.

export type ColumnFilter =
  | { kind: "blank" }
  | { kind: "nonblank" }
  | { kind: "gt"; n: number }
  | { kind: "lt"; n: number }
  | { kind: "eq"; n: number }
  | { kind: "between"; n: number; n2: number }
  | { kind: "values"; values: string[] };

export type ColumnFilters = Record<string, ColumnFilter>;

const NIL = 0.005; // below half a paisa is nil

export function isBlankAmount(v: unknown): boolean {
  if (v === null || v === undefined || v === "") return true;
  const n = Number(v);
  return Number.isFinite(n) ? Math.abs(n) < NIL : false;
}

/** The key a cell has in a tick-list: an amount is its figure to the paisa ("2.50", "-32000.00", "0.00"), anything else is its text. A blank cell is "". */
export function valueKey(v: unknown): string {
  if (typeof v === "number" && Number.isFinite(v)) return (Math.round(v * 100) / 100 + 0).toFixed(2);
  return String(v ?? "");
}

/** A tick-list key shown as full rupees with Indian grouping and no symbol, as Excel's list would: "2,28,399.00", "-32,000.00", "0.00". */
export function formatKey(key: string): string {
  if (key === "") return "(Blanks)";
  const n = Number(key);
  if (!Number.isFinite(n) || !/^-?\d+(\.\d+)?$/.test(key)) return key;
  return n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function matches(value: unknown, f: ColumnFilter): boolean {
  switch (f.kind) {
    case "blank":
      return isBlankAmount(value);
    case "nonblank":
      return !isBlankAmount(value);
    case "gt":
      return Number(value) > f.n;
    case "lt":
      return Number(value) < f.n;
    case "eq":
      return Math.abs(Number(value) - f.n) < NIL;
    case "between": {
      const v = Number(value);
      return v >= Math.min(f.n, f.n2) - NIL && v <= Math.max(f.n, f.n2) + NIL;
    }
    case "values":
      return f.values.includes(valueKey(value));
  }
}

/** Rows that pass EVERY column's filter (filters on different columns are ANDed, as in Excel). `except` leaves one column out, which is how a column's
 * own list shows the values that are still possible given the other columns' filters. */
export function applyFilters<T extends Record<string, unknown>>(rows: readonly T[], filters: ColumnFilters, except?: string): T[] {
  const active = Object.entries(filters).filter(([k]) => k !== except);
  if (!active.length) return [...rows];
  return rows.filter((r) => active.every(([k, f]) => matches(r[k], f)));
}

export function describeFilter(f: ColumnFilter): string {
  switch (f.kind) {
    case "blank":
      return "Blanks";
    case "nonblank":
      return "Non-blanks";
    case "gt":
      return `> ${f.n}`;
    case "lt":
      return `< ${f.n}`;
    case "eq":
      return `= ${f.n}`;
    case "between":
      return `${f.n} to ${f.n2}`;
    case "values":
      return f.values.length === 1 ? f.values[0] : `${f.values.length} selected`;
  }
}

/** Sets or clears one column's filter without touching the others. */
export function withFilter(filters: ColumnFilters, key: string, f: ColumnFilter | null): ColumnFilters {
  const next = { ...filters };
  if (f === null) delete next[key];
  else next[key] = f;
  return next;
}

/** Distinct keys of a column in the order they first appear, for the tick-list. */
export function distinctValues<T extends Record<string, unknown>>(rows: readonly T[], key: string): string[] {
  const seen = new Set<string>();
  for (const r of rows) seen.add(valueKey(r[key]));
  return [...seen];
}

/** The same keys in the order Excel lists them: figures smallest to largest (blank first), text A to Z. */
export function sortedKeys(keys: readonly string[], amount: boolean): string[] {
  const out = [...keys];
  if (amount) out.sort((a, b) => (a === "" ? -1 : b === "" ? 1 : Number(a) - Number(b)));
  else out.sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  return out;
}
