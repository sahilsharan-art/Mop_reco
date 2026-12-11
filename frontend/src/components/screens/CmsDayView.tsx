import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { apiQuery, display, fullRupees, params, type Row } from "../../lib/api";
import { useUiState } from "../../lib/uiState";
import { useWorkspace } from "../Workspace";
import { Skeleton } from "../ui";
import { DataTable } from "../DataTable";
import { drillFor } from "./CmsStoreView";
import type { ColumnFilters } from "../../lib/columnFilter";

type Day = { rows: Row[]; total: Row; day: string; first: string; last: string };

// the columns, named as the wide grid names them (the API's own keys on the left)
const HEADS: [string, string][] = [
  ["store", "STORE NAME"],
  ["opening", "Opening"],
  ["deposit", "Deposit"],
  ["cms_same_day", "CMS (Same Day)"],
  ["cms_next_day", "CMS (Next Day)"],
  ["closing", "Closing"],
];
const KEY_OF = Object.fromEntries(HEADS.map(([k, l]) => [l, k]));

/** The date one step away, as an ISO date (calendar arithmetic in UTC, so a clock change never moves it). */
function shift(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** CMS Reco for ONE deposit date: pick the date, read every store's block for it - Opening + Deposit - CMS (same day) - CMS (next day) = Closing.
 * The same effective chain as the wide grid and the by-store table; the table below has the Excel-style filters. */
export function CmsDayView() {
  const { filter } = useWorkspace();
  const [picked, setPicked] = useUiState<string>("cms.day.date", ""); // empty = the period's last date
  const [filters, setFilters] = useUiState<ColumnFilters>("cms.day.filters", {});
  const { data, isPending, isError, error } = useQuery(apiQuery<Day>(`/cms/day?${params(filter, picked ? { day: picked } : {})}`));
  if (isPending) return <Skeleton rows={8} height={18} label="Reading the CMS chain" />;
  if (isError || !data)
    return (
      <div className="empty-state">
        <h3>That deposit date is not in this period</h3>
        <p className="muted">{error instanceof Error ? error.message : "The date could not be read."}</p>
        <button type="button" className="cf-clear-all" onClick={() => setPicked("")}>
          Use the last date of the period
        </button>
      </div>
    );
  const day = data.day;
  const rows: Row[] = data.rows.map((r) => Object.fromEntries(HEADS.map(([k, l]) => [l, r[k]])));
  const broken = data.rows.filter((r) => Number(r["check"] ?? 0) !== 0).length;
  const total = data.total;
  const go = (iso: string) => iso >= data.first && iso <= data.last && setPicked(iso);
  return (
    <>
      <div className="table-toolbar cms-day-pick">
        <label className="muted" htmlFor="cms-day">
          Deposit date
        </label>
        <button type="button" className="cms-day-step" aria-label="Previous date" disabled={day <= data.first} onClick={() => go(shift(day, -1))}>
          <ChevronLeft size={16} />
        </button>
        <input id="cms-day" type="date" min={data.first} max={data.last} value={day} onChange={(e) => e.target.value && go(e.target.value)} />
        <button type="button" className="cms-day-step" aria-label="Next date" disabled={day >= data.last} onClick={() => go(shift(day, 1))}>
          <ChevronRight size={16} />
        </button>
        <strong>{display(day)}</strong>
        <span className="muted">
          {rows.length.toLocaleString("en-IN")} stores · period {display(data.first)} to {display(data.last)}
        </span>
      </div>
      <p className="muted cms-day-total">
        All stores on {display(day)}: Opening {fullRupees(Number(total["opening"] ?? 0))} + Deposit {fullRupees(Number(total["deposit"] ?? 0))} − CMS (Same Day){" "}
        {fullRupees(Number(total["cms_same_day"] ?? 0))} − CMS (Next Day) {fullRupees(Number(total["cms_next_day"] ?? 0))} = Closing {fullRupees(Number(total["closing"] ?? 0))}
      </p>
      {broken ? (
        <p className="notice notice-error" role="alert">
          MISMATCH: {broken} store(s) do not add up on {display(day)} (Opening + Deposit − CMS same day − CMS next day ≠ Closing).
        </p>
      ) : null}
      <DataTable
        rows={rows}
        columns={HEADS.map(([, l]) => l)}
        caption="stores"
        rupees
        drillFor={(key, row) => (KEY_OF[key] && KEY_OF[key] !== "store" ? drillFor(KEY_OF[key], String(row["STORE NAME"]), day, day) : null)}
        columnFilters={filters}
        onColumnFiltersChange={setFilters}
      />
    </>
  );
}
