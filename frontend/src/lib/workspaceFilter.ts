// The sidebar filter that is remembered across a refresh. Pure: no React, no imports.
//
// What is remembered is only what the person CHOSE: a date equal to the run's default is saved as "" (meaning "the run's default"), and the run is
// never saved - a refreshed tab always opens on the latest completed run, over its whole range, unless the person had picked other dates. That way
// a later run that extends the range is not hidden behind a date nobody chose.
export interface FilterShape {
  run_id: string;
  date_from: string;
  date_to: string;
  store: string;
  region: string;
  cluster: string;
}
/** What is saved: no run, and "" for a date that is the run's default. */
export interface StoredFilter {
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
  stores: string[];
  hierarchy?: { has_any: boolean; stores: { store: string; region: string; cluster: string }[] };
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** The filter as it is saved: the run is dropped and a date that equals the current default is saved as "" (follows the default from then on). */
export function toStored(f: FilterShape, defaults: FilterShape): StoredFilter {
  return {
    date_from: f.date_from === defaults.date_from ? "" : f.date_from,
    date_to: f.date_to === defaults.date_to ? "" : f.date_to,
    store: f.store,
    region: f.region,
    cluster: f.cluster,
  };
}

/** A saved filter as the screens use it: "" becomes the default of that field and the run is always the default (latest completed) run. Not a validation. */
export function expandFilter(stored: unknown, defaults: FilterShape): FilterShape {
  const s = stored && typeof stored === "object" ? (stored as Record<string, unknown>) : {};
  return {
    run_id: defaults.run_id,
    date_from: str(s.date_from) || defaults.date_from,
    date_to: str(s.date_to) || defaults.date_to,
    store: str(s.store),
    region: str(s.region),
    cluster: str(s.cluster),
  };
}

/** True when two filters select the same thing: the run is ignored and "" dates mean the defaults (a saved and an applied filter are comparable). */
export function sameFilter(a: unknown, b: unknown, defaults: FilterShape): boolean {
  const x = expandFilter(a, defaults);
  const y = expandFilter(b, defaults);
  return x.date_from === y.date_from && x.date_to === y.date_to && x.store === y.store && x.region === y.region && x.cluster === y.cluster;
}

/**
 * A saved filter, made safe against what the server knows now, then expanded: dates the person chose must both be set, valid, in order and inside the
 * latest run's range (else the run's default dates); a store, region or cluster that no longer exists becomes "all". The run is always the default.
 */
export function sanitizeFilter(stored: unknown, b: BootstrapFacts, defaults: FilterShape): FilterShape {
  if (!stored || typeof stored !== "object") return expandFilter(null, defaults);
  const s = stored as Record<string, unknown>;
  const okDate = (d: string) => DATE.test(d) && (!b.date_from || !b.date_to || (d >= b.date_from && d <= b.date_to));
  // In the saved form "" means "the run's default", not "missing": expand first, then check the pair that will actually be used
  // (so "1 July to the latest date" - an explicit start with a default end - is kept).
  let date_from = str(s.date_from);
  let date_to = str(s.date_to);
  if (date_from || date_to) {
    const from = date_from || defaults.date_from;
    const to = date_to || defaults.date_to;
    if (!(okDate(from) && okDate(to) && from <= to)) {
      date_from = "";
      date_to = "";
    }
  }
  const rows = b.hierarchy?.stores ?? [];
  const stores = new Set([...b.stores, ...rows.map((r) => r.store)]);
  const regions = new Set(rows.map((r) => r.region));
  const clusters = new Set(rows.map((r) => r.cluster));
  const store = str(s.store);
  const region = str(s.region);
  const cluster = str(s.cluster);
  return expandFilter(
    {
      date_from,
      date_to,
      store: store && stores.has(store) ? store : "",
      region: region && regions.has(region) ? region : "",
      cluster: cluster && clusters.has(cluster) ? cluster : "",
    },
    defaults,
  );
}

/**
 * Once, when the workspace first opens: rewrite what was remembered into its safe form (drops a run saved by an earlier build, an out-of-range date,
 * a store that is gone). Done at open only: a date typed later, even outside the range, is the person's own and is applied as typed.
 */
export function hydrateFilter(
  store: { get<T>(key: string, initial: T): T; set<T>(key: string, value: T): void },
  key: string,
  b: BootstrapFacts,
  defaults: FilterShape,
): void {
  const raw = store.get<unknown>(key, null);
  if (raw === null) return;
  const clean = toStored(sanitizeFilter(raw, b, defaults), defaults);
  if (JSON.stringify(clean) !== JSON.stringify(raw)) store.set(key, clean);
}
