import { Fragment, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { apiQuery, display, fullRupees, params, type Row } from "../../lib/api";
import { useDrill, type Level } from "../Drill";
import { useUiState } from "../../lib/uiState";
import { useWorkspace } from "../Workspace";
import { Skeleton } from "../ui";
import { ColumnFilterMenu } from "../ColumnFilterMenu";
import { applyFilters, distinctValues, sortedKeys, withFilter, type ColumnFilters } from "../../lib/columnFilter";

type Summary = { rows: Row[]; total: Row; columns: string[] };
type Days = { rows: Row[]; quiet_days: number; store: string };

const FIGURES: [string, string][] = [
  ["opening", "Opening"],
  ["deposit", "Cash/CMS deposit"],
  ["cms_same_day", "CMS credited same day"],
  ["cms_next_day", "CMS credited next day"],
  ["closing", "Closing"],
];
type SortKey = "store" | "opening" | "deposit" | "cms_same_day" | "cms_next_day" | "closing" | "check";

/** Where a deposit or a CMS figure comes from: a deposit opens that store's PTC voucher(s), a CMS figure the agency slips credited. `from`..`to` is one
 * day for a date row and the whole period for a store row. */
export function drillFor(key: string, store: string, from: string, to: string): Level | null {
  const crumb = `${store} · ${from === to ? display(from) : "period"}`;
  if (key === "deposit") return { kind: "panel", panel: "vouchers", query: { store, kind: "deposit", date_from: from, date_to: to }, crumb };
  if (key === "cms_same_day") return { kind: "panel", panel: "slips", query: { store, date_from: from, date_to: to, lag: "0" }, crumb };
  if (key === "cms_next_day") return { kind: "panel", panel: "slips", query: { store, date_from: from, date_to: to, lag: "1" }, crumb };
  return null;
}

function Amount({ k, v, level }: { k: string; v: unknown; level: Level | null }) {
  const drill = useDrill();
  const n = Number(v ?? 0);
  const text = fullRupees(n);
  if (!level || !n) return <>{text}</>;
  return (
    <button type="button" className="amount-link" onClick={() => drill.open(level)}>
      {text}
    </button>
  );
}

/** One store's dates, top to bottom: Date | Opening | Deposit | CMS same day | CMS next day | Closing. */
function StoreDays({ store, span }: { store: string; span: number }) {
  const { filter } = useWorkspace();
  const { data, isPending, isError } = useQuery(apiQuery<Days>(`/cms/store-days?${params(filter, { store })}`));
  if (isPending)
    return (
      <tr className="cms-days">
        <td colSpan={span} className="muted">
          Reading {store}…
        </td>
      </tr>
    );
  if (isError || !data)
    return (
      <tr className="cms-days">
        <td colSpan={span} className="muted">
          {store} could not be read.
        </td>
      </tr>
    );
  return (
    <tr className="cms-days">
      <td colSpan={span}>
        <div className="table-scroll cms-days-scroll">
          <table>
            <thead>
              <tr>
                <th>Date</th>
                {FIGURES.map(([k, l]) => (
                  <th key={k}>{l}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => {
                const d = String(r["date"]);
                return (
                  <tr key={d}>
                    <td className="sticky-cell">{display(d)}</td>
                    {FIGURES.map(([k]) => (
                      <td key={k} className="numeric">
                        <Amount k={k} v={r[k]} level={drillFor(k, store, d, d)} />
                      </td>
                    ))}
                  </tr>
                );
              })}
              {!data.rows.length ? (
                <tr>
                  <td colSpan={FIGURES.length + 1} className="muted">
                    Nothing moved for {store} in this period.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
        {data.quiet_days ? <p className="muted cms-quiet">{data.quiet_days} day(s) with no deposit, no credit and no balance are not listed.</p> : null}
      </td>
    </tr>
  );
}

/** The CMS chain read down the page (replaces the wide grid as the default view, which is still on its own tab): one row per store for the period, a
 * store opens onto its dates. Every figure is the same effective chain the wide grid shows (overrides included). Amounts are full rupees. */
export function CmsStoreView() {
  const { filter } = useWorkspace();
  const { data } = useQuery(apiQuery<Summary>(`/cms/stores?${params(filter)}`));
  const [query, setQuery] = useUiState<string>("cms.stores.query", "");
  const [sortKey, setSortKey] = useUiState<SortKey>("cms.stores.sort", "store");
  const [desc, setDesc] = useUiState<boolean>("cms.stores.desc", false);
  const [openStore, setOpenStore] = useUiState<string>("cms.stores.open", "");
  // Excel-style column filters (blanks, non-blanks, greater / less / equal, a tick-list of stores); kept with the rest of the page state
  const [filters, setFilters] = useUiState<ColumnFilters>("cms.stores.filters", {});
  const from = filter.date_from;
  const to = filter.date_to;
  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = applyFilters(data?.rows ?? [], filters).filter((r) => !q || String(r["store"]).toLowerCase().includes(q));
    const sorted = [...list].sort((a, b) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      const diff = typeof av === "number" && typeof bv === "number" ? av - bv : String(av ?? "").localeCompare(String(bv ?? ""), undefined, { numeric: true });
      return (desc ? -diff : diff) || String(a["store"]).localeCompare(String(b["store"]));
    });
    return sorted;
  }, [data, query, sortKey, desc, filters]);
  const shownTotal = useMemo(() => {
    const sum = (k: string) => rows.reduce((s, r) => s + Number(r[k] ?? 0), 0);
    return { opening: sum("opening"), deposit: sum("deposit"), cms_same_day: sum("cms_same_day"), cms_next_day: sum("cms_next_day"), closing: sum("closing"), check: sum("check") };
  }, [rows]);
  if (!data) return <Skeleton rows={8} height={18} label="Reading the CMS chain" />;
  // the stores still possible given the OTHER columns' filters, for the store tick-list
  // a column's tick-list: its distinct values among the rows the OTHER columns' filters still allow, smallest to largest (stores A to Z)
  const choicesFor = (k: SortKey) => sortedKeys(distinctValues(applyFilters(data.rows, filters, k), k), k !== "store");
  const head = (key: SortKey, text: string) => (
    <th className="sw-sort" aria-sort={sortKey === key ? (desc ? "descending" : "ascending") : "none"}>
      <button
        type="button"
        onClick={() => {
          if (sortKey === key) setDesc(!desc);
          else {
            setSortKey(key);
            setDesc(key !== "store");
          }
        }}
      >
        {text}
        <span aria-hidden>{sortKey === key ? (desc ? " ▾" : " ▴") : ""}</span>
      </button>
      <ColumnFilterMenu
        title={text}
        kind={key === "store" ? "text" : "amount"}
        filter={filters[key]}
        values={choicesFor(key)}
        onChange={(f) => setFilters((prev) => withFilter(prev, key, f))}
        onSort={(d) => {
          // the menu's Sort entries drive the table's own sort (the same state the heading click moves)
          setSortKey(key);
          setDesc(d);
        }}
      />
    </th>
  );
  const span = FIGURES.length + 2;
  const filtered = Object.keys(filters).length > 0;
  const narrowed = query.trim() !== "" || filtered;
  const totals: Record<string, unknown> = narrowed ? { ...shownTotal } : data.total;
  const badChecks = rows.filter((r) => Number(r["check"] ?? 0) !== 0).length;
  return (
    <>
      <p className="muted">
        One row per store for {from ? display(from) : "the first loaded date"} to {to ? display(to) : "the last"}. Opening is the first day's opening, the flows are added up, closing is the last day's;
        click a store for its dates, a deposit or a CMS figure for the vouchers or slips behind it.
      </p>
      <div className="table-toolbar">
        <div className="search-field">
          <Search size={16} />
          <input aria-label="Find a store" placeholder="Find a store" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        <span className="muted">{rows.length.toLocaleString("en-IN")} stores</span>
        {filtered ? (
          <button type="button" className="cf-clear-all" onClick={() => setFilters({})}>
            Clear all filters ({Object.keys(filters).length})
          </button>
        ) : null}
      </div>
      {badChecks ? (
        <div className="alert alert-danger" role="alert">
          <b>MISMATCH</b> — {badChecks} store row(s) do not add up (Opening + Deposit − CMS same day − CMS next day ≠ Closing); see the Check column.
        </div>
      ) : null}
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              {head("store", "Store")}
              {FIGURES.map(([k, l]) => (
                <Fragment key={k}>{head(k as SortKey, l)}</Fragment>
              ))}
              {head("check", "Check")}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const store = String(r["store"]);
              const open = openStore === store;
              return (
                <Fragment key={store}>
                  <tr className="sw-row" aria-expanded={open} onClick={() => setOpenStore(open ? "" : store)}>
                    <td className="sticky-cell">
                      <b>{store}</b>
                    </td>
                    {FIGURES.map(([k]) => (
                      <td key={k} className="numeric" onClick={(e) => e.stopPropagation()}>
                        <Amount k={k} v={r[k]} level={from && to ? drillFor(k, store, from, to) : null} />
                      </td>
                    ))}
                    <td className="numeric">{Number(r["check"] ?? 0) === 0 ? <span className="muted">✓</span> : <b className="stmt-bad">{fullRupees(Number(r["check"]))}</b>}</td>
                  </tr>
                  {open ? <StoreDays store={store} span={span} /> : null}
                </Fragment>
              );
            })}
            {!rows.length ? (
              <tr>
                <td colSpan={span} className="muted">
                  No stores match.
                </td>
              </tr>
            ) : null}
          </tbody>
          <tfoot>
            <tr className="strip-total">
              <td>{narrowed ? "Total (shown)" : "Total"}</td>
              {FIGURES.map(([k]) => (
                <td key={k} className="numeric">
                  {fullRupees(Number(totals[k] ?? 0))}
                </td>
              ))}
              <td className="numeric">{Number(totals["check"] ?? 0) === 0 ? <span className="muted">✓</span> : <b className="stmt-bad">{fullRupees(Number(totals["check"]))}</b>}</td>
            </tr>
          </tfoot>
        </table>
      </div>
    </>
  );
}
