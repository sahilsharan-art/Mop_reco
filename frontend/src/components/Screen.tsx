import type React from "react";
import { useState, useMemo, useEffect, useDeferredValue } from "react";
import { useUiState, useResetOnChange, pickAllowed } from "../lib/uiState";
import { useSuspenseQuery, useQueryClient } from "@tanstack/react-query";
import {
  Search,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Download,
  MoreHorizontal,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  AlertTriangle,
  Wallet,
  TrendingUp,
  ShieldCheck,
  Save,
  Plus,
  UploadCloud,
  Sparkles,
} from "lucide-react";
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
} from "recharts";
import { toast } from "sonner";
import {
  screenQuery,
  params,
  display,
  displayCr2,
  displayExact,
  money,
  api,
  download,
  type TableData,
  type Summary,
  type Row,
  type MatrixColumn,
} from "../lib/api";
import { screenPath } from "../lib/paths";
import { useWorkspace } from "./Workspace";
import { useDrill, type Level } from "./Drill";
import { Button, Modal, Pill } from "./ui";
import {
  titles,
  columns,
  label,
  heatOf,
  toneFor,
  rowTone,
  type ScreenKind,
} from "./table-utils";
export type { ScreenKind } from "./table-utils";
// CLAUDE.md 6.9d: no cash receivable is ever shown negative on screen (a credit above its deposit is a data-quality item, listed elsewhere)
const shown = (key: string, v: unknown) =>
  key === "cash_receivable" && typeof v === "number" ? Math.max(0, v) : v;
// only flows add up; balances, thresholds and anything mixing exception types must never be summed down a page (CLAUDE.md 6.9a)
const ADDITIVE =
  /^(total_sale|digital_sale|cash_sale|digital_received|digital_receivable|cash_deposit|cash_received|cash_expense_income)$/;
import { ReviewAction } from "./ReviewAction";
import { BulkUpload } from "./screens/BulkUpload";
import { SummaryView } from "./screens/SummaryView";
import { ByDate } from "./screens/ByDateSheet";
import { TaskDashboard } from "./screens/TaskDashboard";
import { RecordModal } from "./screens/RecordModal";
import { MasterModal } from "./screens/MasterModal";
import { CreateUser } from "./screens/CreateUser";
import { UploadModal } from "./screens/UploadModal";
// a task's amount is shown as the plain figure (2,254.00), whatever the Rs / Cr switch says (2026-12-03)
const plainAmount = (v: unknown) => Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
/** The click-through behind a cell of the generic tables: a store-day figure opens its ledger, a task opens its bill / voucher / slips. */
function cellDrill(kind: string, key: string, row: Record<string, unknown>): Level | null {
  if (kind === "cash" && typeof row[key] === "number" && row["store"] && (row["date"] || row["business_date"]) && !/^(total_sale|digital_sale)$/.test(key))
    return { kind: "panel", panel: "store-day", query: { store: String(row["store"]), business_date: String(row["business_date"] ?? row["date"]) }, crumb: `${row["store"]} · ${row["business_date"] ?? row["date"]}` };
  if (kind === "tasks" && (key === "Detail" || key === "Amount") && row["Store"]) {
    const type = String(row["Type"] ?? "");
    const m = /^Bill (.+?)(?:,|$)/.exec(String(row["Detail"] ?? ""));
    if (type === "Open bill" && m) return { kind: "panel", panel: "bill", query: { bill_no: m[1], business_date: String(row["Business date"]), store: String(row["Store"]) }, crumb: m[1] };
    if (type === "High float") return { kind: "panel", panel: "store-day", query: { store: String(row["Store"]), business_date: String(row["Business date"]) }, crumb: `${row["Store"]} · ${row["Business date"]}` };
    if (type === "CMS not done") return { kind: "panel", panel: "slips", query: { store: String(row["Store"]), date_from: String(row["Business date"]), date_to: String(row["Business date"]) }, crumb: "CMS slips" };
  }
  return null;
}

// the choices of the Status and Sort selects; a remembered value that is not among them is dropped on read (see pickAllowed)
const STATUS_VALUES: Partial<Record<ScreenKind, string[]>> = {
  tasks: ["open", "replied", "under_review", "closed"],
  exceptions: ["open", "under_investigation", "closed", "auto_resolved"],
};
// Store Task: the Type select (value = the API's task_type) - the same three types as the Summary tiles
const TASK_TYPES: { value: string; label: string }[] = [
  { value: "open_bill", label: "Open bill" },
  { value: "cms_not_done", label: "CMS not done" },
  { value: "high_float", label: "High float" },
];
const SORT_VALUES: Partial<Record<ScreenKind, string[]>> = {
  tasks: ["Overdue first, oldest due", "Largest amount"],
  exceptions: ["Amount (high to low)", "Amount (low to high)", "Date (oldest first)", "Date (newest first)", "Store"],
};

export function Screen({ kind }: { kind: ScreenKind }) {
  const drill = useDrill();
  const { filter, bootstrap } = useWorkspace();
  const qc = useQueryClient();
  // what the person chose on this screen is remembered across visits and a refresh (lib/uiState.ts); modals and busy flags are not
  const k = (field: string) => `screen.${kind}.${field}`;
  const [page, setPage] = useUiState<number>(k("page"), 0);
  const [searchInput, setSearchInput] = useUiState<string>(k("searchInput"), "");
  // the debounced copy starts as the restored text, so a restored search applies at once instead of after the delay
  const [search, setSearch] = useState(searchInput);
  const [storedStatus, setStatus] = useUiState<string>(k("status"), "");
  const [storedSort, setSort] = useUiState<string>(k("sort"), "");
  const [storedType, setType] = useUiState<string>(k("type"), "");
  const [dateFrom, setDateFrom] = useUiState<string>(k("dateFrom"), "");
  const [dateTo, setDateTo] = useUiState<string>(k("dateTo"), "");
  const defaultMaster = bootstrap.masters[0]?.key ?? "store";
  const [storedMaster, setMaster] = useUiState<string>(k("master"), defaultMaster);
  // A remembered choice may no longer exist (a master removed, a changed option list). An unknown master would be a 404 that takes the whole screen
  // down with no select left to correct it, so every remembered choice is checked on read and falls back to the default.
  const status = pickAllowed(storedStatus, ["", "all", ...(STATUS_VALUES[kind] ?? [])], "");
  const sort = pickAllowed(storedSort, ["", ...(SORT_VALUES[kind] ?? [])], "");
  const taskType = pickAllowed(storedType, ["", ...TASK_TYPES.map((t) => t.value)], "");
  const master = pickAllowed(storedMaster, bootstrap.masters.map((m) => m.key), defaultMaster);
  const [selected, setSelected] = useState<Row | null>(null);
  const [showUpload, setShowUpload] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [editMaster, setEditMaster] = useState(false);
  // typing must not fire one request per keystroke; a new period/run/store must not leave the user on page 7 of 2
  useEffect(() => {
    const t = setTimeout(() => setSearch(searchInput), 350);
    return () => clearTimeout(t);
  }, [searchInput]);
  const filterKey = JSON.stringify(filter);
  // only a CHANGE of the filter resets the page: a page restored on mount must stay, but a filter changed while this screen was away still resets it
  useResetOnChange(filterKey, () => setPage(0), k("seenFilter"));
  // the path comes from the shared builder, so the prefetcher (lib/prefetch.ts) warms exactly the key this screen reads
  const endpoint = screenPath(kind, filter, { page, search, status, sort, master, type: taskType, dateFrom, dateTo });
  // the previous result stays on screen while the next one loads (no blank page, no spinner flash on every filter change)
  const deferredEndpoint = useDeferredValue(endpoint);
  const updating = deferredEndpoint !== endpoint;
  const { data } = useSuspenseQuery(screenQuery(deferredEndpoint));
  const table = data as TableData;
  const summary = data as Summary;
  const [withdraw, setWithdraw] = useState<Row | null>(null);
  const [bulkReplies, setBulkReplies] = useState(false);
  const [localSort, setLocalSort] = useUiState<{
    key: string;
    desc: boolean;
  } | null>(k("localSort"), null);
  const rows = useMemo(() => {
    let items = [...(table.rows ?? [])];
    if (search && kind !== "tasks")
      items = items.filter((r) =>
        Object.values(r).some((v) =>
          String(v).toLowerCase().includes(search.toLowerCase()),
        ),
      );
    if (localSort)
      items.sort((a, b) => {
        const av = a[localSort.key],
          bv = b[localSort.key];
        const diff =
          typeof av === "number" && typeof bv === "number"
            ? av - bv
            : String(av ?? "").localeCompare(String(bv ?? ""));
        return localSort.desc ? -diff : diff;
      });
    return items;
  }, [table.rows, search, localSort, kind]);
  const shownColumns =
    kind === "masters" ? (table.fields ?? []) : (columns[kind] ?? []);
  async function exportData() {
    try {
      await download(`/export/${kind}?${params(filter, kind === "tasks" ? { status, search, task_type: taskType, bdate_from: dateFrom, bdate_to: dateTo } : { status, search })}`);
      toast.success("Export downloaded.");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Export failed.");
    }
  }
  if (kind === "summary") return <SummaryView data={summary} />;
  return (
    <div aria-busy={updating} style={updating ? { opacity: 0.6, transition: "opacity .15s" } : undefined}>
      {kind === "tasks" ? null : (
      <div className="section-heading">
        {/* the page title and its record count are not shown on Store Task and Cash Position (2026-12-03); the buttons stay */}
        {kind === "tasks" || kind === "cash" ? null : (
        <div>
            <h2>{titles[kind]}</h2>
            <p>
              {typeof table.total === "number"
                ? `${table.total.toLocaleString("en-IN")} records${
                    table.groups
                      ? ` · not received ${money(table.groups.not_received.value)} (${table.groups.not_received.count.toLocaleString("en-IN")}) · received, not billed ${money(table.groups.received_not_billed.value)} (${table.groups.received_not_billed.count.toLocaleString("en-IN")})`
                      : ""
                  }`
                : kind === "masters"
                  ? `Version ${table.version ?? "—"}`
                  : "Account administration"}
            </p>
          </div>
        )}
        <div className="toolbar-actions">
          {["cash", "float", "exceptions"].includes(kind) ? (
            <Button variant="secondary" onClick={exportData}>
              <Download size={15} />
              Export all filtered records
            </Button>
          ) : null}
          {kind === "cash" ? (
            <Button
              variant="secondary"
              onClick={() =>
                download(`/store-sheet/export?${params(filter)}`).catch((e) =>
                  toast.error(String(e)),
                )
              }
            >
              <Download size={15} />
              Audited store workbook
            </Button>
          ) : null}
          {kind === "uploads" ? (
            <Button onClick={() => setShowUpload(true)}>
              <UploadCloud size={16} />
              Upload report
            </Button>
          ) : null}
          {kind === "users" ? (
            <Button onClick={() => setShowCreate(true)}>
              <Plus size={16} />
              Add user
            </Button>
          ) : null}
          {kind === "masters" ? (
            <Button
              disabled={!table.in_database}
              onClick={() => setEditMaster(true)}
            >
              <Save size={15} />
              Edit master
            </Button>
          ) : null}
        </div>
      </div>
      )}
      {kind === "masters" && !table.in_database ? (
        <div className="alert alert-warning">
          Masters are still sourced from Excel. Editing stays blocked until the
          existing master migration is complete.
        </div>
      ) : null}
      {kind === "cash" ? <ByDate /> : null}
      {kind === "tasks" && table.summary ? <TaskDashboard summary={table.summary as Record<string, unknown>} /> : null}
      <div className="table-toolbar">
        <div className="search-field">
          <Search size={16} />
          <input
            aria-label="Search records"
            placeholder={
              kind === "tasks"
                ? "Search store, bill or reply"
                : "Search this page"
            }
            value={searchInput}
            onChange={(e) => {
              setSearchInput(e.target.value);
              setPage(0);
            }}
          />
        </div>
        {kind === "masters" ? (
          <select
            aria-label="Master selection"
            value={master}
            onChange={(e) => {
              setMaster(e.target.value);
              setLocalSort(null);
            }}
          >
            {bootstrap.masters.map((x) => (
              <option key={x.key} value={x.key}>
                {x.title}
              </option>
            ))}
          </select>
        ) : null}
        {kind === "tasks" || kind === "exceptions" ? (
          <>
            <select
              aria-label="Status filter"
              value={status}
              onChange={(e) => {
                setStatus(e.target.value);
                setPage(0);
              }}
            >
              <option value="">{kind === "tasks" ? "Live tasks" : "Open and under investigation"}</option>
              <option value="all">{kind === "tasks" ? "All, including closed" : "All, including closed"}</option>
              {(STATUS_VALUES[kind] ?? []).map((x) => (
                <option key={x} value={x}>
                  {label(x)}
                </option>
              ))}
            </select>
            {kind === "tasks" ? (
              <>
                <select
                  aria-label="Type filter"
                  value={taskType}
                  onChange={(e) => {
                    setType(e.target.value);
                    setPage(0);
                  }}
                >
                  <option value="">All types</option>
                  {TASK_TYPES.map((t) => (
                    <option key={t.value} value={t.value}>
                      {t.label}
                    </option>
                  ))}
                </select>
                <label className="toolbar-date">
                  <span>From</span>
                  <input type="date" aria-label="Task date from" value={dateFrom} min={filter.date_from || undefined} max={dateTo || filter.date_to || undefined} onChange={(e) => setDateFrom(e.target.value)} />
                </label>
                <label className="toolbar-date">
                  <span>To</span>
                  <input type="date" aria-label="Task date to" value={dateTo} min={dateFrom || filter.date_from || undefined} max={filter.date_to || undefined} onChange={(e) => setDateTo(e.target.value)} />
                </label>
              </>
            ) : null}
            <select
              aria-label="Sort records"
              value={sort}
              onChange={(e) => {
                setSort(e.target.value);
                setPage(0);
              }}
            >
              {(SORT_VALUES[kind] ?? []).map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </>
        ) : null}
        <span className="toolbar-count">
          {kind === "tasks" && typeof table.total === "number" && table.total > rows.length
            ? `${rows.length.toLocaleString("en-IN")} of ${table.total.toLocaleString("en-IN")} shown - narrow the filters or use Export for all`
            : `${rows.length.toLocaleString("en-IN")} shown`}
        </span>
      </div>
      <div className="table-scroll">
        <table className={kind === "tasks" ? "task-grid" : undefined}>
          <thead>
            <tr>
              {shownColumns.map((key) => (
                <th
                  key={key}
                  aria-sort={
                    localSort?.key === key
                      ? localSort.desc
                        ? "descending"
                        : "ascending"
                      : "none"
                  }
                >
                  <Button
                    variant="icon"
                    className="sort-head"
                    onClick={() =>
                      setLocalSort({
                        key,
                        desc: localSort?.key === key ? !localSort.desc : false,
                      })
                    }
                  >
                    {label(key)}
                    {localSort?.key === key ? (
                      localSort.desc ? (
                        <ArrowDown size={13} />
                      ) : (
                        <ArrowUp size={13} />
                      )
                    ) : (
                      <ArrowUpDown size={13} />
                    )}
                  </Button>
                </th>
              ))}
              {["tasks", "float", "exceptions", "users", "uploads"].includes(
                kind,
              ) ? (
                <th>Actions</th>
              ) : null}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr
                data-tone={kind === "tasks" ? undefined : rowTone(row)}
                key={String(
                  row["_id"] ??
                    row["id"] ??
                    row["exception_key"] ??
                    `${row["store"]}-${row["date"] ?? row["business_date"]}-${i}`,
                )}
              >
                {shownColumns.map((key, index) => (
                  <td
                    key={key}
                    style={
                      index === 0
                        ? undefined
                        : kind === "tasks"
                          ? undefined
                          : heatOf(shown(key, row[key]), rows, key)
                    }
                    className={`${index === 0 ? "sticky-cell" : ""} ${typeof row[key] === "number" ? (kind === "tasks" ? "numeric" : `numeric heat ${(shown(key, row[key]) as number) < 0 ? "heat-neg" : ""}`) : ""}`}
                  >
                    {/status|role|active|negative_float/.test(
                      key.toLowerCase(),
                    ) ? (
                      <Pill tone={toneFor(key, row[key])}>
                        {display(row[key], key)}
                      </Pill>
                    ) : kind !== "tasks" &&
                      /^(type|reason|exception_type)$/i.test(key) &&
                      typeof row[key] === "string" ? (
                      <span className="type-chip">
                        {label(String(row[key]))}
                      </span>
                    ) : (
                      (() => {
                        const to = cellDrill(kind, key, row);
                        const text = kind === "tasks" && key === "Amount" && typeof row[key] === "number" ? plainAmount(row[key]) : (kind === "cash" || kind === "exceptions" ? displayExact : displayCr2)(shown(key, row[key]), key);
                        return to && row[key] ? <button type="button" className="amount-link" onClick={() => drill.open(to)}>{text}</button> : text;
                      })()
                    )}
                  </td>
                ))}
                {["tasks", "float", "exceptions", "users", "uploads"].includes(
                  kind,
                ) ? (
                  <td>
                    <Button
                      variant="icon"
                      title={
                        kind === "uploads"
                          ? "Withdraw and archive upload"
                          : "Open record"
                      }
                      disabled={
                        kind === "uploads" && row["status"] === "deleted"
                      }
                      aria-label={`${kind === "uploads" ? "Withdraw upload" : "Open"} ${display(row["Task id"] ?? row["store"] ?? row["display_name"] ?? row["reference"])}`}
                      onClick={() =>
                        kind === "uploads" ? setWithdraw(row) : setSelected(row)
                      }
                    >
                      <MoreHorizontal size={18} />
                    </Button>
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
          {rows.length > 1 &&
          kind !== "exceptions" &&
          shownColumns.some((k) => ADDITIVE.test(k)) ? (
            <tfoot>
              <tr>
                {shownColumns.map((key, index) => {
                  const nums = rows
                    .map((r) => r[key])
                    .filter((x) => typeof x === "number") as number[];
                  const tot = nums.reduce((a, b) => a + b, 0);
                  return (
                    <td
                      key={key}
                      className={`${index === 0 ? "sticky-cell" : ""} numeric ${tot < 0 ? "heat-neg" : ""}`}
                    >
                      {index === 0
                        ? `Page total · ${rows.length}`
                        : nums.length && ADDITIVE.test(key)
                          ? (kind === "cash" || kind === "exceptions" ? displayExact : displayCr2)(tot, key)
                          : ""}
                    </td>
                  );
                })}
                {["tasks", "float", "exceptions", "users", "uploads"].includes(
                  kind,
                ) ? (
                  <td />
                ) : null}
              </tr>
            </tfoot>
          ) : null}
        </table>
        {rows.length === 0 ? (
          <div className="empty-state">
            <Search size={26} />
            <h3>No matching records</h3>
            <p>Try another store, period or status.</p>
          </div>
        ) : null}
      </div>
      {!["masters", "users", "uploads", "tasks"].includes(kind) ? (
        <div className="pagination">
          <span>
            Page {page + 1} · {table.total ?? 0} records
          </span>
          <Button
            variant="icon"
            aria-label="Previous page"
            disabled={page === 0}
            onClick={() => setPage(page - 1)}
          >
            <ChevronLeft size={17} />
          </Button>
          <Button
            variant="icon"
            aria-label="Next page"
            disabled={(page + 1) * 50 >= (table.total ?? 0)}
            onClick={() => setPage(page + 1)}
          >
            <ChevronRight size={17} />
          </Button>
        </div>
      ) : null}
      {withdraw ? (
        <ReviewAction
          title="Withdraw upload"
          path={`/uploads/${withdraw["id"]}/withdraw`}
          details={{
            ...withdraw,
            effect:
              "Archive the original file; preserve upload history. Refused while a run is active.",
          }}
          close={() => setWithdraw(null)}
          done={() => qc.invalidateQueries()}
        />
      ) : null}
      {bulkReplies ? (
        <BulkUpload
          kind="replies"
          close={() => setBulkReplies(false)}
          done={() => qc.invalidateQueries()}
        />
      ) : null}
      {selected ? (
        <RecordModal
          kind={kind}
          row={selected}
          close={() => setSelected(null)}
          refresh={() => qc.invalidateQueries({ queryKey: ["screen"] })}
        />
      ) : null}
      {showUpload ? (
        <UploadModal
          close={() => setShowUpload(false)}
          refresh={() => qc.invalidateQueries({ queryKey: ["screen"] })}
        />
      ) : null}
      {showCreate ? (
        <CreateUser
          close={() => setShowCreate(false)}
          refresh={() => qc.invalidateQueries({ queryKey: ["screen"] })}
        />
      ) : null}
      {editMaster ? (
        <MasterModal
          name={master}
          data={table}
          close={() => setEditMaster(false)}
          refresh={() => qc.invalidateQueries({ queryKey: ["screen"] })}
        />
      ) : null}
    </div>
  );
}
