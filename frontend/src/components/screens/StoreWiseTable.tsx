import { Fragment, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Search } from "lucide-react";
import { apiQuery } from "../../lib/api";
import { taskStoresPath } from "../../lib/paths";
import { ageTone, agingOf, filterStores, maxValues, sortStores, totalsOf, type Aging, type StoreChip, type StoreRow, type StoreSort } from "../../lib/storeWise";
import { useUiState } from "../../lib/uiState";
import { useWorkspace } from "../Workspace";
import { Skeleton } from "../ui";

type StoreWise = { groups: { type: string; label: string }[]; rows: StoreRow[]; total: [number, number][]; aging_buckets?: string[]; aging_total?: Aging };

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
// whole rupees with Indian grouping, whatever the Rs / Cr switch says (a store's task volume is a few thousand rupees)
const whole = (v: unknown) => Math.round(Number(v ?? 0)).toLocaleString("en-IN");

// one tone per group, the same three colours as the Store Tasks tiles on Summary (blue, orange, green)
const TONES = ["sw-blue", "sw-orange", "sw-green"];
const GROUP_NAMES: Record<string, string> = { open_bill: "EDC other", high_float: "High float", cms_not_done: "CMS not deposited" };

const BUCKET_TONES = ["sw-age-fresh", "sw-age-aging", "sw-age-old"];
const TONE_INDEX = { fresh: 0, aging: 1, old: 2 } as const;

/** The aging bar of a store: tasks by age bucket (0-7, 8-30, 31+ days), each segment the share of that store's tickets. */
function AgingBar({ aging, labels }: { aging: Aging; labels: string[] }) {
  const total = aging.buckets.reduce((a, b) => a + b, 0);
  const text = labels.map((l, i) => `${aging.buckets[i] ?? 0} in ${l}`).join(", ");
  return (
    <div className="sw-mix" role="img" aria-label={text} title={text}>
      {total ? aging.buckets.map((n, i) => (n ? <i key={i} className={BUCKET_TONES[i % 3]} style={{ flex: n }} /> : null)) : null}
    </div>
  );
}

/** The Store Task store-wise summary: one row per store, three groups of (tickets, value) for LIVE tasks only. Sortable, searchable, with a
 * mix bar per store and a value bar per cell. The figures are the API's own (the same `store_tasks._filtered` the Store Task list uses); this
 * component only filters, sorts and draws them. Follows the sidebar's dates, region / cluster and store. */
export function StoreWiseSummary() {
  const { filter } = useWorkspace();
  const { data } = useQuery(apiQuery<StoreWise>(taskStoresPath(filter)));
  // the "show stores with ..." chips were removed (2026-12-08); a value remembered by a browser is ignored so the list is never narrowed with no way back
  const chip: StoreChip = "all";
  const [sortKey, setSortKey] = useUiState<StoreSort>("taskStores.sort", "v1");
  const [desc, setDesc] = useUiState<boolean>("taskStores.desc", true);
  const [compact, setCompact] = useUiState<boolean>("taskStores.compact", false);
  const [query, setQuery] = useUiState<string>("taskStores.query", "");
  const [openStore, setOpenStore] = useUiState<string>("taskStores.open", "");
  // hands a store code to the Store Task list's own search box (its remembered state), so the button shows that store's tasks
  const [, setTaskSearch] = useUiState<string>("screen.tasks.searchInput", "");

  const types = useMemo(() => (data?.groups ?? []).map((g) => g.type), [data]);
  const names = useMemo(() => (data?.groups ?? []).map((g) => GROUP_NAMES[g.type] ?? g.label), [data]);
  const shown = useMemo(() => (data ? sortStores(filterStores(data.rows, types, chip, query), sortKey, desc) : []), [data, types, chip, query, sortKey, desc]);
  const maxes = useMemo(() => maxValues(data?.rows ?? [], types.length), [data, types]);
  // the whole estate's total when nothing narrows the list, otherwise the total of the stores shown
  const narrowed = chip !== "all" || query.trim() !== "";
  const total = !data ? [] : narrowed ? totalsOf(shown, types.length) : data.total;
  const bucketLabels = data?.aging_buckets ?? [];
  const hasAging = bucketLabels.length > 0;
  const agingTotal = !data || !hasAging ? undefined : narrowed ? agingOf(shown, bucketLabels.length) : (data.aging_total ?? agingOf(shown, bucketLabels.length));
  const span = 1 + (data?.groups.length ?? 0) * 2 + (hasAging ? 2 : 0);

  const header = (key: StoreSort, text: string, extra = "", rowSpan?: number) => {
    const active = sortKey === key;
    return (
      <th rowSpan={rowSpan} className={`sw-sort ${extra}`} aria-sort={active ? (desc ? "descending" : "ascending") : "none"}>
        <button
          type="button"
          onClick={() => {
            if (active) setDesc(!desc);
            else {
              setSortKey(key);
              setDesc(key !== "store");
            }
          }}
        >
          {text}
          <span aria-hidden>{active ? (desc ? " ▾" : " ▴") : ""}</span>
        </button>
      </th>
    );
  };

  return (
    <>
    <section className="task-type-card sw-card">
      <header className="sw-head">
        <div>
          <h3>Store-wise summary</h3>
        </div>
        <div className="sw-tools">
          <label className="sw-search">
            <Search size={14} aria-hidden />
            <input aria-label="Find a store code" placeholder="Find a store code" value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
          <button type="button" className="sw-chip" aria-pressed={compact} onClick={() => setCompact(!compact)}>
            {compact ? "Comfortable" : "Compact"}
          </button>
        </div>
      </header>
      {!data ? (
        <Skeleton rows={8} height={18} label="Reading the stores" />
      ) : !data.rows.length ? (
        <p className="muted">No live tasks for this selection.</p>
      ) : (
        <>
          <div className={`sw-scroll${compact ? " sw-compact" : ""}`}>
            <table className="sw-table">
              <thead>
                <tr>
                  {header("store", "Store", "sw-left sw-first", 2)}
                  {data.groups.map((g, i) => (
                    <th key={g.type} colSpan={2} className={`sw-group ${TONES[i % 3]}`}>
                      {names[i]}
                    </th>
                  ))}
                  {hasAging ? <th colSpan={2} className="sw-group sw-grey">Aging (days since business date)</th> : null}
                </tr>
                <tr>
                  {data.groups.map((g, i) => (
                    <Fragment key={g.type}>
                      {header(`n${i}`, "Tickets", "sw-num sw-sub")}
                      {header(`v${i}`, "Value", "sw-num sw-sub")}
                    </Fragment>
                  ))}
                  {hasAging ? (
                    <>
                      {header("old", "Oldest", "sw-num sw-sub")}
                      <th className="sw-sub sw-left sw-legend">
                        {bucketLabels.map((l, i) => (
                          <span key={l}>
                            <i className={BUCKET_TONES[i % 3]} />
                            {l}
                          </span>
                        ))}
                      </th>
                    </>
                  ) : null}
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => {
                  const live = r.cells.reduce((s, c) => s + c[0], 0);
                  const open = openStore === r.store;
                  return (
                    <Fragment key={r.store}>
                      <tr className="sw-row" onClick={() => setOpenStore(open ? "" : r.store)} aria-expanded={open}>
                        <td className="sw-left">
                          <span className="sw-code">{r.store}</span>
                        </td>
                        {r.cells.map(([n, v], i) => (
                          <Fragment key={i}>
                            <td className="sw-num sw-lead">{n ? <span className={`sw-pill ${TONES[i % 3]}`}>{n0(n)}</span> : <span className="sw-zero">–</span>}</td>
                            <td className="sw-num sw-val">
                              {v ? (
                                <>
                                  <i className={`sw-bar ${TONES[i % 3]}`} style={{ width: `${Math.round((v / maxes[i]) * 100)}%` }} />
                                  <span>{whole(v)}</span>
                                </>
                              ) : (
                                <span className="sw-zero">–</span>
                              )}
                            </td>
                          </Fragment>
                        ))}
                        {hasAging ? (
                          <>
                            <td className="sw-num sw-lead">
                              {r.aging && r.aging.buckets.some((n) => n) ? (
                                <span className={`sw-age ${BUCKET_TONES[TONE_INDEX[ageTone(r.aging.oldest)]]}`}>{n0(r.aging.oldest)} d</span>
                              ) : (
                                <span className="sw-zero">–</span>
                              )}
                            </td>
                            <td>{r.aging ? <AgingBar aging={r.aging} labels={bucketLabels} /> : null}</td>
                          </>
                        ) : null}
                      </tr>
                      {open ? (
                        <tr className="sw-detail">
                          <td colSpan={span}>
                            <span>
                              <b>{r.store}</b> · {n0(live)} live {live === 1 ? "ticket" : "tickets"}
                            </span>
                            <button type="button" className="sw-chip" onClick={() => setTaskSearch(r.store)}>
                              Show {r.store} tasks below <ArrowRight size={13} aria-hidden />
                            </button>
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                })}
                {!shown.length ? (
                  <tr>
                    <td colSpan={span} className="sw-empty">
                      No stores match.
                    </td>
                  </tr>
                ) : null}
              </tbody>
              <tfoot>
                <tr className="sw-total">
                  <td className="sw-left">{narrowed ? "Total (shown)" : "Total"}</td>
                  <td />
                  {total.map(([n, v], i) => (
                    <Fragment key={i}>
                      <td className="sw-num">{n0(n)}</td>
                      <td className="sw-num">{whole(v)}</td>
                    </Fragment>
                  ))}
                  {hasAging && agingTotal ? (
                    <>
                      <td className="sw-num">{n0(agingTotal.oldest)} d</td>
                      <td>
                        <AgingBar aging={agingTotal} labels={bucketLabels} />
                      </td>
                    </>
                  ) : null}
                </tr>
              </tfoot>
            </table>
          </div>
          <p className="sw-foot">
            Showing {n0(shown.length)} of {n0(data.rows.length)} stores · click a heading to sort, a row for the store
          </p>
        </>
      )}
    </section>
    </>
  );
}
