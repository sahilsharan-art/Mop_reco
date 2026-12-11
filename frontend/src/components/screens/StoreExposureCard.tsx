import { Link } from "@tanstack/react-router";
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, Search, Store } from "lucide-react";
import { fullRupees, moneyCr2, type Row } from "../../lib/api";
import { label } from "../table-utils";
import { useWorkspace } from "../Workspace";
import { useUiState, useResetOnChange, pickAllowed } from "../../lib/uiState";
import { EXPOSURE_COLUMNS, EXPOSURE_DEFAULT_SIZE, EXPOSURE_SIZES, exposureView, floorReceivable } from "../../lib/summaryCards";
import { DashCard } from "./DashCard";

const n0 = (v: number) => v.toLocaleString("en-IN");
/** the exact rupee figure, shown on hover whatever the Rs / Cr switch says */
const exact = (v: unknown) => (typeof v === "number" ? fullRupees(v) : undefined);

/** The per-store exposure table of the selected period (same columns and values as before), as a card with a search box, a page-size select,
 * "a - b of n", previous / next and sortable headers. What was searched, sorted and paged is remembered; a changed filter returns to page 1. */
export function StoreExposureCard({ rows }: { rows: Row[] }) {
  const { filter } = useWorkspace();
  const [search, setSearch] = useUiState<string>("summary.exposure.search", "");
  const [storedSize, setSize] = useUiState<number>("summary.exposure.size", EXPOSURE_DEFAULT_SIZE);
  const [page, setPage] = useUiState<number>("summary.exposure.page", 0);
  const [sort, setSort] = useUiState<string>("summary.exposure.sort", "");
  const size = pickAllowed(storedSize, EXPOSURE_SIZES, 25);
  // only a CHANGE of the filter returns to page 1 (a restored page stays; a filter changed while away still resets it)
  useResetOnChange(JSON.stringify(filter), () => setPage(0), "summary.exposure.seenFilter");
  const view = exposureView(rows, { search, sort, size, page });
  const [sortKey, sortDir] = sort.split(":");
  const sortBy = (key: string) => {
    setSort(sortKey === key && sortDir === "asc" ? `${key}:desc` : `${key}:asc`);
    setPage(0);
  };
  return (
    <DashCard
      title="Store Exposure"
      icon={Store}
      className="exposure-card"
      action={
        <div className="exposure-tools">
          <label className="exposure-search">
            <Search size={15} aria-hidden />
            <input
              aria-label="Search store"
              placeholder="Search store…"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(0);
              }}
            />
          </label>
          <select
            aria-label="Rows per page"
            className="exposure-size"
            value={size}
            onChange={(e) => {
              setSize(Number(e.target.value));
              setPage(0);
            }}
          >
            {EXPOSURE_SIZES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <span className="exposure-range">{view.total ? `${n0(view.from)} – ${n0(view.to)} of ${n0(view.total)}` : "0 of 0"}</span>
          <button type="button" className="exposure-step" aria-label="Previous page" disabled={view.page === 0} onClick={() => setPage(view.page - 1)}>
            <ChevronLeft size={16} />
          </button>
          <button type="button" className="exposure-step" aria-label="Next page" disabled={view.page + 1 >= view.pages} onClick={() => setPage(view.page + 1)}>
            <ChevronRight size={16} />
          </button>
        </div>
      }
    >
      <div className="table-scroll">
        <table className="exposure-table">
          <thead>
            <tr>
              {EXPOSURE_COLUMNS.map((k) => (
                <th key={k} aria-sort={sortKey === k ? (sortDir === "desc" ? "descending" : "ascending") : "none"}>
                  <button type="button" className="exposure-sort" onClick={() => sortBy(k)}>
                    {label(k)}
                    {sortKey === k ? sortDir === "desc" ? <ArrowDown size={12} /> : <ArrowUp size={12} /> : <ArrowUpDown size={12} />}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {view.rows.map((r) => (
              <tr key={String(r["store"])}>
                <td className="exposure-store">{String(r["store"] ?? "")}</td>
                <td className="numeric" title={exact(r["total_sale"])}>{moneyCr2(r["total_sale"])}</td>
                <td className="numeric" title={exact(r["digital_sale"])}>{moneyCr2(r["digital_sale"])}</td>
                <td className="numeric" title={exact(r["digital_received"])}>{moneyCr2(r["digital_received"])}</td>
                <td className="numeric" title={exact(r["digital_receivable"])}>{moneyCr2(r["digital_receivable"])}</td>
                <td className="numeric" title={exact(floorReceivable(r["cash_receivable"]))}>{moneyCr2(floorReceivable(r["cash_receivable"]))}</td>
                <td className={`numeric ${Number(r["closing_balance"]) > 0 ? "exposure-pos" : Number(r["closing_balance"]) < 0 ? "exposure-neg" : ""}`} title={exact(r["closing_balance"])}>{moneyCr2(r["closing_balance"])}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!view.rows.length ? (
          <div className="empty-state">
            <Search size={24} />
            <h3>No matching stores</h3>
          </div>
        ) : null}
      </div>
      <div className="exposure-foot">
        <span>Selected period · exact values</span>
        <Link to="/cash">Open Cash Position →</Link>
      </div>
    </DashCard>
  );
}
