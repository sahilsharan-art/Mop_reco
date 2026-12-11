import { Fragment, useMemo, useRef, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { CalendarDays, Download, Minus, Plus } from "lucide-react";
import { toast } from "sonner";
import { apiQuery, download, display, fullRupees, params, type Row } from "../../lib/api";
import { summaryByDatePath, summaryByDateStoresPath } from "../../lib/paths";
import { useWorkspace } from "../Workspace";
import { useUiState, useUiSet } from "../../lib/uiState";
import { Button, Skeleton } from "../ui";
import { Collapsible } from "./shared";
import { useDrill } from "../Drill";

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
// CLAUDE.md 6.9d: a cash receivable is never shown negative (a credit above its deposit is a Defect B data item, listed on the Float screen)
const floor0 = (v: unknown) => Math.max(0, Number(v ?? 0));

/** The store-wise sale-and-cash sheet by business date (columns A..N), each date opening onto its stores. It was on Summary; it is the cash book, so it
 * lives on Cash Position now (2026-12-05). */
/* ---------------------------------------------------------------- the store-wise sheet, by business date */
const SHEET_COLUMNS: [string, string][] = [
  ["total_sale", "Total sale"],
  ["digital_sale", "Digital sale"],
  ["digital_received", "Digital received"],
  ["digital_receivable", "Digital receivable"],
  ["opening_balance", "Opening balance"],
  ["cash_sale", "Cash sale"],
  ["cash_deposit", "Cash deposit"],
  ["cash_received", "Cash received"],
  ["cash_receivable", "Cash receivable"],
  ["cash_expense_income", "Cash expense/income"],
  ["closing_balance", "Closing balance"],
];
// the by-date sheet is store-day sized: every amount is the exact rupee figure (Rs 3,48,00,000.00), whatever the header Rs / Cr switch says (2026-12-07)
const money = (v: unknown) => (typeof v === "number" ? fullRupees(v) : "—");
const cell = (key: string, v: unknown) => money(key === "cash_receivable" ? floor0(v) : v);

export function ByDate() {
  const { filter } = useWorkspace();
  // which sections and dates are open is remembered across visits and a refresh; a remembered date that is not in the current data renders nothing
  const [open] = useUiState<boolean>("cash.section.byDate", false);
  const [openDates, dateSet] = useUiSet("cash.openDates");
  const { data } = useQuery({ ...apiQuery<{ rows: Row[]; date_check: Row[] }>(summaryByDatePath(filter), open), placeholderData: keepPreviousData });
  const dates = (data?.rows ?? []).filter((r) => r["date"] !== "TOTAL").map((r) => String(r["date"]));
  const toggle = (d: string) => dateSet.toggle(d);
  // "Expand all": every store-day of the period comes in ONE read and is drawn a window at a time (a plain table of every store on every date would
  // be tens of thousands of rows). It is not remembered across visits - reopening it would read the whole period again.
  const [all, setAll] = useState(false);
  const [folded, setFolded] = useState<Set<string>>(new Set());
  const bulk = useQuery(apiQuery<Bulk>(summaryByDateStoresPath(filter), open && all));
  const foldToggle = (d: string) =>
    setFolded((prev) => {
      const n = new Set(prev);
      if (n.has(d)) n.delete(d);
      else n.add(d);
      return n;
    });
  return (
    <Collapsible card icon={CalendarDays} title="Store-wise sale and cash — by business date" meta={data ? `${n0(dates.length)} business dates` : "Opens onto every store, day by day"} stateKey="cash.section.byDate">
      {!data ? (
        <Skeleton rows={8} height={18} label="Reading the business dates" />
      ) : (
        <>
          <div className="toolbar-actions">
            <Button
              variant="secondary"
              disabled={all && bulk.isPending}
              onClick={() => {
                dateSet.clear();
                setFolded(new Set());
                setAll(true);
              }}
            >
              {all && bulk.isPending ? "Expanding…" : "Expand all"}
            </Button>
            <Button
              variant="secondary"
              onClick={() => {
                setAll(false);
                setFolded(new Set());
                dateSet.clear();
              }}
            >
              Collapse all
            </Button>
            <Button variant="secondary" onClick={() => download(`/summary/by-date/export?${params(filter)}`).catch((e) => toast.error(String(e.message ?? e)))}>
              <Download size={15} />
              Export to Excel
            </Button>
          </div>
          {data.date_check.length ? (
            <div className="alert alert-danger" role="alert">
              <b>MISMATCH</b> — {n0(data.date_check.length)} date row(s) differ from the sum of their own stores; first: {String(data.date_check[0]["date"])} · {String(data.date_check[0]["column"])} (difference {money(data.date_check[0]["difference"])}).
            </div>
          ) : null}
          {all ? (
            bulk.data ? (
              <AllDates dateRows={data.rows} bulk={bulk.data} folded={folded} toggle={foldToggle} />
            ) : bulk.isError ? (
              <div className="alert alert-danger" role="alert">
                The stores could not be read: {String((bulk.error as Error)?.message ?? bulk.error)}
              </div>
            ) : (
              <Skeleton rows={8} height={18} label="Reading every store, every date" />
            )
          ) : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th />
                    <th>Date</th>
                    <th>Store</th>
                    {SHEET_COLUMNS.map(([k, l]) => (
                      <th key={k}>{l}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((r) => {
                    const d = String(r["date"]);
                    const total = d === "TOTAL";
                    const isOpen = openDates.has(d);
                    return (
                      <Fragment key={d}>
                        <tr className={total ? "strip-total" : ""}>
                          <td>
                            {total ? null : (
                              <Button variant="icon" aria-label={`${isOpen ? "Collapse" : "Expand"} ${display(d)}`} aria-expanded={isOpen} onClick={() => toggle(d)}>
                                {isOpen ? <Minus size={14} /> : <Plus size={14} />}
                              </Button>
                            )}
                          </td>
                          <td className="sticky-cell">{total ? "TOTAL" : display(d)}</td>
                          <td>{String(r["store"])}</td>
                          {SHEET_COLUMNS.map(([k]) => (
                            <td key={k} className="numeric">
                              <DateCell k={k} v={r[k]} date={total ? "" : d} />
                            </td>
                          ))}
                        </tr>
                        {isOpen ? <DayRows day={d} /> : null}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Collapsible>
  );
}

const SALE_FOCUS: Record<string, "total" | "digital" | "cash"> = { total_sale: "total", digital_sale: "digital", cash_sale: "cash" };

/** A date's consolidated row: the sale columns open the stores of that date; the other columns have no list behind them at date level. */
function DateCell({ k, v, date }: { k: string; v: unknown; date: string }) {
  const drill = useDrill();
  const focus = SALE_FOCUS[k];
  if (!date || !focus || !Number(v)) return <>{cell(k, v)}</>;
  return <button type="button" className="amount-link" onClick={() => drill.open({ kind: "sale-stores", date, focus })}>{cell(k, v)}</button>;
}

/** A store-day cell opens that store-day's ledger: its components, and from each component the bills, vouchers and slips behind it. */
function StoreCell({ k, v, store, date }: { k: string; v: unknown; store: string; date: string }) {
  const drill = useDrill();
  if (!Number(v)) return <>{cell(k, v)}</>;
  return <button type="button" className="amount-link" onClick={() => drill.open({ kind: "panel", panel: "store-day", query: { store, business_date: date }, crumb: `${store} · ${date}` })}>{cell(k, v)}</button>;
}

function DayRows({ day }: { day: string }) {
  const { filter } = useWorkspace();
  const { data, isPending } = useQuery(apiQuery<{ rows: Row[] }>(`/summary/by-date/${day}?${params(filter)}`));
  if (isPending || !data)
    return (
      <tr>
        <td colSpan={3 + SHEET_COLUMNS.length} className="muted">
          Reading {display(day)}…
        </td>
      </tr>
    );
  return (
    <>
      {data.rows.map((r) => (
        <tr key={String(r["store"])} className="day-store-row">
          <td />
          <td />
          <td className="store-indent">{String(r["store"])}</td>
          {SHEET_COLUMNS.map(([k]) => (
            <td key={k} className="numeric">
              <StoreCell k={k} v={r[k]} store={String(r["store"])} date={day} />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

type Bulk = { columns: string[]; rows: (string | number)[][] };
const ROW_H = 48; // every row of the expanded sheet is this tall (styles.css .bda-row), which is what lets a window of rows stand in for all of them
const OVERSCAN = 12;

/** The whole sheet expanded: a date row, then its stores, for every date. Only the rows in (and just around) the scroll window are in the page; the
 * rest are two spacer rows of the right height, so the scroll bar is the real length. A date is folded with its own button. */
function AllDates({ dateRows, bulk, folded, toggle }: { dateRows: Row[]; bulk: Bulk; folded: Set<string>; toggle: (d: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [top, setTop] = useState(0);
  const at = useMemo(() => SHEET_COLUMNS.map(([k]) => 2 + bulk.columns.indexOf(k)), [bulk.columns]);
  const stores = useMemo(() => {
    const by = new Map<string, (string | number)[][]>();
    for (const r of bulk.rows) {
      const d = String(r[0]);
      const list = by.get(d);
      if (list) list.push(r);
      else by.set(d, [r]);
    }
    return by;
  }, [bulk]);
  const items = useMemo(() => {
    const out: ({ kind: "date"; row: Row } | { kind: "store"; day: string; row: (string | number)[] })[] = [];
    for (const r of dateRows) {
      const d = String(r["date"]);
      out.push({ kind: "date", row: r });
      if (d !== "TOTAL" && !folded.has(d)) for (const sr of stores.get(d) ?? []) out.push({ kind: "store", day: d, row: sr });
    }
    return out;
  }, [dateRows, stores, folded]);
  const viewport = box.current?.clientHeight ?? 640;
  const first = Math.max(0, Math.floor(top / ROW_H) - OVERSCAN);
  const last = Math.min(items.length, Math.ceil((top + viewport) / ROW_H) + OVERSCAN);
  const span = 3 + SHEET_COLUMNS.length;
  return (
    <div className="table-scroll" ref={box} onScroll={(e) => setTop(e.currentTarget.scrollTop)}>
      <table className="bda-table">
        <thead>
          <tr>
            <th />
            <th>Date</th>
            <th>Store</th>
            {SHEET_COLUMNS.map(([k, l]) => (
              <th key={k}>{l}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {first > 0 ? (
            <tr aria-hidden style={{ height: first * ROW_H }}>
              <td colSpan={span} style={{ padding: 0, border: 0 }} />
            </tr>
          ) : null}
          {items.slice(first, last).map((it) => {
            if (it.kind === "date") {
              const d = String(it.row["date"]);
              const total = d === "TOTAL";
              const isFolded = folded.has(d);
              return (
                <tr key={`d-${d}`} className={`bda-row${total ? " strip-total" : ""}`}>
                  <td>
                    {total ? null : (
                      <Button variant="icon" aria-label={`${isFolded ? "Expand" : "Collapse"} ${display(d)}`} aria-expanded={!isFolded} onClick={() => toggle(d)}>
                        {isFolded ? <Plus size={14} /> : <Minus size={14} />}
                      </Button>
                    )}
                  </td>
                  <td className="sticky-cell">{total ? "TOTAL" : display(d)}</td>
                  <td>{String(it.row["store"])}</td>
                  {SHEET_COLUMNS.map(([k]) => (
                    <td key={k} className="numeric">
                      <DateCell k={k} v={it.row[k]} date={total ? "" : d} />
                    </td>
                  ))}
                </tr>
              );
            }
            const store = String(it.row[1]);
            return (
              <tr key={`s-${it.day}-${store}`} className="bda-row day-store-row">
                <td />
                <td />
                <td className="store-indent">{store}</td>
                {SHEET_COLUMNS.map(([k], c) => (
                  <td key={k} className="numeric">
                    <StoreCell k={k} v={it.row[at[c]]} store={store} date={it.day} />
                  </td>
                ))}
              </tr>
            );
          })}
          {last < items.length ? (
            <tr aria-hidden style={{ height: (items.length - last) * ROW_H }}>
              <td colSpan={span} style={{ padding: 0, border: 0 }} />
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  );
}
