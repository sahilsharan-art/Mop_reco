/** Pure helpers for the Store Task "Store-wise summary" table: filter, sort and total the rows the API sends. No React. */
export type Aging = { oldest: number; buckets: number[] };
export type StoreRow = { store: string; cells: [number, number][]; aging?: Aging };
export type StoreChip = "all" | "open_bill" | "high_float" | "cms_not_done";
/** "store", or tickets / value of the group at that index (n0, v0, n1, v1, ...). */
export type StoreSort = "store" | "old" | `n${number}` | `v${number}`;

export const STORE_CHIPS: { value: StoreChip; label: string }[] = [
  { value: "all", label: "All stores" },
  { value: "open_bill", label: "With EDC other" },
  { value: "high_float", label: "With high float" },
  { value: "cms_not_done", label: "With CMS pending" },
];

/** A store is in a chip's list when it has at least one live ticket of that type. `types` is the API's group order. */
export function filterStores(rows: StoreRow[], types: string[], chip: StoreChip, query: string): StoreRow[] {
  const q = query.trim().toUpperCase();
  const gi = chip === "all" ? -1 : types.indexOf(chip);
  return rows.filter((r) => (!q || r.store.toUpperCase().includes(q)) && (chip === "all" || (gi >= 0 && (r.cells[gi]?.[0] ?? 0) > 0)));
}

/** Numbers sort by value, high to low when `desc`; the store code breaks ties so the order never depends on the input order. */
export function sortStores(rows: StoreRow[], key: StoreSort, desc: boolean): StoreRow[] {
  const pick = (r: StoreRow): number | string => {
    if (key === "store") return r.store;
    if (key === "old") return r.aging?.oldest ?? 0;
    const i = Number(key.slice(1));
    return r.cells[i]?.[key[0] === "n" ? 0 : 1] ?? 0;
  };
  return [...rows].sort((a, b) => {
    const av = pick(a);
    const bv = pick(b);
    const d = typeof av === "number" && typeof bv === "number" ? av - bv : String(av).localeCompare(String(bv));
    return (desc ? -d : d) || a.store.localeCompare(b.store);
  });
}

export function totalsOf(rows: StoreRow[], groups: number): [number, number][] {
  return Array.from({ length: groups }, (_, i) => [rows.reduce((s, r) => s + (r.cells[i]?.[0] ?? 0), 0), rows.reduce((s, r) => s + (r.cells[i]?.[1] ?? 0), 0)] as [number, number]);
}

/** The largest value in each group over ALL rows, so a bar means the same thing whichever chip or search is on. At least 1. */
export function maxValues(rows: StoreRow[], groups: number): number[] {
  return Array.from({ length: groups }, (_, i) => Math.max(1, ...rows.map((r) => r.cells[i]?.[1] ?? 0)));
}

/** The oldest age and the tasks per aging bucket over a set of rows (the Total row of the aging columns). */
export function agingOf(rows: StoreRow[], buckets: number): Aging {
  return {
    oldest: Math.max(0, ...rows.map((r) => r.aging?.oldest ?? 0)),
    buckets: Array.from({ length: buckets }, (_, i) => rows.reduce((s, r) => s + (r.aging?.buckets[i] ?? 0), 0)),
  };
}

/** Tone of an age in days: fresh, getting old, old. The limits are the aging buckets' own (7 and 30 days). */
export function ageTone(days: number): "fresh" | "aging" | "old" {
  return days > 30 ? "old" : days > 7 ? "aging" : "fresh";
}
