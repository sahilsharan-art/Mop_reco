import { useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Search,
  ChevronLeft,
  ChevronRight,
} from "lucide-react";
import { type Row, display, fullRupees } from "../lib/api";
import { Button, Pill } from "./ui";
import { label, toneFor, rowTone, heatOf } from "./table-utils";
import { useDrill, type Level } from "./Drill";
import { ColumnFilterMenu } from "./ColumnFilterMenu";
import { applyFilters, distinctValues, sortedKeys, withFilter, type ColumnFilters } from "../lib/columnFilter";
export function DataTable({
  rows,
  columns,
  actions,
  searchable = true,
  caption = "records",
  pageSize = 50,
  drillFor,
  rupees = false,
  columnFilters,
  onColumnFiltersChange,
}: {
  rows: Row[];
  columns: string[];
  actions?: (row: Row) => React.ReactNode;
  searchable?: boolean;
  caption?: string;
  pageSize?: number;
  /** a cell that has something behind it returns the level to open (the click-through panel) */
  drillFor?: (key: string, row: Row) => Level | null;
  /** every number in the table is an amount shown as full rupees (exact, two decimals) whatever the Rs / Cr switch says; text is untouched */
  rupees?: boolean;
  /** opt-in Excel-style filter menu in every heading (the first column is a text list, every other column an amount column). The page owns the state so it can keep it. */
  columnFilters?: ColumnFilters;
  onColumnFiltersChange?: (f: ColumnFilters) => void;
}) {
  const filterable = columnFilters !== undefined && onColumnFiltersChange !== undefined;
  const activeFilters = columnFilters ?? {};
  const show = (v: unknown, key: string) => (rupees && typeof v === "number" ? fullRupees(v) : display(v, key));
  const drill = useDrill();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{ key: string; desc: boolean } | null>(null);
  const [page, setPage] = useState(0);
  const filtered = useMemo(() => {
    const out = applyFilters(rows, activeFilters).filter((r) =>
      Object.values(r).some((v) =>
        display(v).toLowerCase().includes(search.toLowerCase()),
      ),
    );
    if (sort)
      out.sort((a, b) => {
        const av = a[sort.key],
          bv = b[sort.key];
        const n =
          typeof av === "number" && typeof bv === "number"
            ? av - bv
            : String(av ?? "").localeCompare(String(bv ?? ""));
        return sort.desc ? -n : n;
      });
    return out;
  }, [rows, search, sort, columnFilters]);
  const current = Math.min(
    page,
    Math.max(0, Math.ceil(filtered.length / pageSize) - 1),
  );
  const shown = filtered.slice(current * pageSize, (current + 1) * pageSize);
  return (
    <>
      {searchable ? (
        <div className="table-toolbar">
          <label className="search-field">
            <Search size={16} />
            <input
              aria-label={`Search ${caption}`}
              placeholder={`Search ${caption}`}
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(0);
              }}
            />
          </label>
          <span className="toolbar-count">
            {filtered.length.toLocaleString()} {caption}
          </span>
          {filterable && Object.keys(activeFilters).length ? (
            <button type="button" className="cf-clear-all" onClick={() => (onColumnFiltersChange!({}), setPage(0))}>
              Clear all filters ({Object.keys(activeFilters).length})
            </button>
          ) : null}
        </div>
      ) : null}
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              {columns.map((key, i) => (
                <th
                  key={key}
                  className={i === 0 ? "sticky-cell" : ""}
                  aria-sort={
                    sort?.key === key
                      ? sort.desc
                        ? "descending"
                        : "ascending"
                      : "none"
                  }
                >
                  <Button
                    variant="icon"
                    className="sort-head"
                    onClick={() => {
                      setSort({
                        key,
                        desc: sort?.key === key ? !sort.desc : false,
                      });
                      setPage(0);
                    }}
                  >
                    {label(key)}
                    {sort?.key === key ? (
                      sort.desc ? (
                        <ArrowDown size={13} />
                      ) : (
                        <ArrowUp size={13} />
                      )
                    ) : (
                      <ArrowUpDown size={13} />
                    )}
                  </Button>
                  {filterable ? (
                    <ColumnFilterMenu
                      title={label(key)}
                      kind={i === 0 ? "text" : "amount"}
                      filter={activeFilters[key]}
                      // built only when this column's menu opens, from the rows the OTHER columns' filters still allow
                      values={() => sortedKeys(distinctValues(applyFilters(rows, activeFilters, key), key), i !== 0)}
                      onChange={(f) => {
                        onColumnFiltersChange!(withFilter(activeFilters, key, f));
                        setPage(0);
                      }}
                      onSort={(desc) => {
                        setSort({ key, desc });
                        setPage(0);
                      }}
                    />
                  ) : null}
                </th>
              ))}
              {actions ? <th>Actions</th> : null}
            </tr>
          </thead>
          <tbody>
            {shown.map((r, index) => (
              <tr
                key={String(r["id"] ?? r["key"] ?? index)}
                data-tone={rowTone(r)}
              >
                {columns.map((key, i) => (
                  <td
                    key={key}
                    className={`${i === 0 ? "sticky-cell " : ""}${typeof r[key] === "number" ? "numeric heat " : ""}${typeof r[key] === "number" && r[key] < 0 ? "heat-neg" : ""}`}
                    style={heatOf(r[key], filtered, key)}
                  >
                    {/status|lifecycle|negative_float/.test(key) ? (
                      <Pill tone={toneFor(key, r[key])}>
                        {show(r[key], key)}
                      </Pill>
                    ) : (
                      (() => {
                        const to = drillFor?.(key, r);
                        const text = show(r[key], key);
                        return to && r[key] ? <button type="button" className="amount-link" onClick={() => drill.open(to)}>{text}</button> : text;
                      })()
                    )}
                  </td>
                ))}
                {actions ? <td>{actions(r)}</td> : null}
              </tr>
            ))}
          </tbody>
        </table>
        {!shown.length ? (
          <div className="empty-state">
            <Search size={24} />
            <h3>No matching {caption}</h3>
          </div>
        ) : null}
      </div>
      {filtered.length > pageSize ? (
        <div className="pagination">
          <span>
            {current * pageSize + 1}–
            {Math.min((current + 1) * pageSize, filtered.length)} of{" "}
            {filtered.length}
          </span>
          <Button
            variant="icon"
            aria-label="Previous page"
            disabled={!current}
            onClick={() => setPage(current - 1)}
          >
            <ChevronLeft size={16} />
          </Button>
          <Button
            variant="icon"
            aria-label="Next page"
            disabled={(current + 1) * pageSize >= filtered.length}
            onClick={() => setPage(current + 1)}
          >
            <ChevronRight size={16} />
          </Button>
        </div>
      ) : null}
    </>
  );
}
