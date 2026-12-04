// The sidebar filter that is remembered across a refresh must still be checked against what the server knows now (a run that is gone,
// a store that was closed). Pure: no React, no imports.
export interface FilterShape {
  run_id: string;
  date_from: string;
  date_to: string;
  store: string;
  region: string;
  cluster: string;
}
export interface BootstrapFacts {
  run_id: number | null;
  date_from: string;
  date_to: string;
  runs: { id?: unknown }[];
  stores: string[];
  hierarchy?: { has_any: boolean; stores: { store: string; region: string; cluster: string }[] };
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const str = (v: unknown): string => (typeof v === "string" ? v : "");

/**
 * A remembered filter, made safe: every field that is no longer valid falls back to `defaults` (run, dates) or to "all" (store, region, cluster).
 * The run must be one the server still lists. The dates of the latest run are known (bootstrap.date_from / date_to), so a remembered date outside them
 * falls back; another run's range is not known to the client, so its dates are only checked for shape and order.
 */
export function sanitizeFilter(stored: unknown, b: BootstrapFacts, defaults: FilterShape): FilterShape {
  if (!stored || typeof stored !== "object") return defaults;
  const s = stored as Record<string, unknown>;
  const runIds = new Set(b.runs.map((r) => String(r.id)));
  let run_id = str(s.run_id);
  if (!run_id || !runIds.has(run_id)) run_id = defaults.run_id;

  const latest = run_id === String(b.run_id ?? "");
  const okDate = (d: string) => DATE.test(d) && (!latest || !b.date_from || !b.date_to || (d >= b.date_from && d <= b.date_to));
  let date_from = str(s.date_from);
  let date_to = str(s.date_to);
  if (!date_from && !date_to) {
    /* both empty = the run's whole range: kept */
  } else if (!(okDate(date_from) && okDate(date_to) && date_from <= date_to)) {
    date_from = defaults.date_from;
    date_to = defaults.date_to;
  }

  const rows = b.hierarchy?.stores ?? [];
  const stores = new Set([...b.stores, ...rows.map((r) => r.store)]);
  const regions = new Set(rows.map((r) => r.region));
  const clusters = new Set(rows.map((r) => r.cluster));
  const store = str(s.store);
  const region = str(s.region);
  const cluster = str(s.cluster);
  return {
    run_id,
    date_from,
    date_to,
    store: store && stores.has(store) ? store : "",
    region: region && regions.has(region) ? region : "",
    cluster: cluster && clusters.has(cluster) ? cluster : "",
  };
}
