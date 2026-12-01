import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, X, ChevronRight, ArrowLeft, Calculator, Info, Search } from "lucide-react";
import { api, params, money, fullRupees, croreText, displayDate, type Row } from "../lib/api";
import { useWorkspace } from "./Workspace";
import { Button } from "./ui";
import { Grid, type Col } from "./screens/shared";

/* ------------------------------------------------------------------------------------------------------------------------------
 * Click an amount on the Summary and a panel opens with what is behind it:
 *   Sale ......... date-wise  ->  store-wise (that date)  ->  bill-wise (that store, that date)
 *   Card / UPI / Total digital ... store-wise top users with the gateways' MDR and GST  ->  that store's transactions
 * Every figure is read from tables the engine already wrote (api_v2_drill.py); this file only draws it. Nothing is written from here.
 * ---------------------------------------------------------------------------------------------------------------------------- */
export type Level =
  | { kind: "sale-dates"; focus: "total" | "cash" }
  | { kind: "sale-stores"; date: string }
  | { kind: "sale-bills"; date: string; store: string }
  | { kind: "mdr"; mode: "card" | "upi" | "digital" }
  | { kind: "mdr-tx"; mode: "card" | "upi" | "digital"; store: string };

const MODE_NAME = { card: "Card", upi: "UPI", digital: "Total digital" } as const;
const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
const pct = (v: unknown) => `${Number(v ?? 0).toFixed(2)}%`;
const dd = (iso: string) => displayDate(iso) ?? iso;

const title = (l: Level) =>
  l.kind === "sale-dates" ? (l.focus === "cash" ? "Cash sale — date-wise" : "Total sale — date-wise")
  : l.kind === "sale-stores" ? `Store-wise sale — ${dd(l.date)}`
  : l.kind === "sale-bills" ? `Bill-wise — ${l.store} · ${dd(l.date)}`
  : l.kind === "mdr" ? `${MODE_NAME[l.mode]} — store-wise & MDR charges`
  : `${l.store} — ${MODE_NAME[l.mode]} transactions`;
const crumb = (l: Level) =>
  l.kind === "sale-dates" ? (l.focus === "cash" ? "Cash sale" : "Total sale") : l.kind === "sale-stores" ? dd(l.date) : l.kind === "sale-bills" ? l.store
  : l.kind === "mdr" ? MODE_NAME[l.mode] : l.store;

/* ---------------------------------------------------------------------------------------------------------------------- context */
const Ctx = createContext<{ open: (l: Level) => void } | null>(null);
export function useDrill() {
  const x = useContext(Ctx);
  return x ?? { open: () => undefined };
}

export function DrillProvider({ children }: { children: ReactNode }) {
  const [stack, setStack] = useState<Level[]>([]);
  const value = useMemo(() => ({ open: (l: Level) => setStack([l]) }), []);
  const push = (l: Level) => setStack((s) => [...s, l]);
  const top = stack[stack.length - 1];
  return (
    <Ctx.Provider value={value}>
      {children}
      {top ? (
        <aside className="drill-backdrop" onClick={() => setStack([])}>
          <div className="drill" role="dialog" aria-label={title(top)} onClick={(e) => e.stopPropagation()}>
            <header className="drill-head">
              <div>
                <div className="drill-crumbs">
                  {stack.map((l, i) => (
                    <span key={i}>
                      {i > 0 ? <ChevronRight size={12} /> : null}
                      <button type="button" disabled={i === stack.length - 1} onClick={() => setStack(stack.slice(0, i + 1))}>{crumb(l)}</button>
                    </span>
                  ))}
                </div>
                <h2>{title(top)}</h2>
              </div>
              <div className="drill-actions">
                {stack.length > 1 ? (
                  <Button variant="secondary" onClick={() => setStack(stack.slice(0, -1))}><ArrowLeft size={14} /> Back</Button>
                ) : null}
                <Button variant="icon" aria-label="Close" onClick={() => setStack([])}><X size={18} /></Button>
              </div>
            </header>
            <div className="drill-body">
              <LevelView level={top} push={push} />
            </div>
          </div>
        </aside>
      ) : null}
    </Ctx.Provider>
  );
}

/* ---------------------------------------------------------------------------------------------------------------------- pieces */
function useDrillData<T>(path: string, extra: Record<string, string>) {
  const { filter } = useWorkspace();
  return useQuery({ queryKey: ["screen", "drill", path, params(filter, extra)], queryFn: () => api<T>(`${path}?${params(filter, extra)}`), retry: false, staleTime: 120000 });
}

function Exact({ value, label, formula, note }: { value: number; label: string; formula?: string; note?: string }) {
  return (
    <section className="drill-exact">
      <div>
        <span>{label}</span>
        <strong>{fullRupees(value)}</strong>
      </div>
      <div className="drill-crore">
        <span>Crore equivalent</span>
        <b>{croreText(value)}</b>
      </div>
      {formula ? <p><Calculator size={14} /> {formula}</p> : null}
      {note ? <p className="muted"><Info size={14} /> {note}</p> : null}
    </section>
  );
}

function Strip({ items }: { items: { label: string; value: string; sub?: string }[] }) {
  return (
    <div className="drill-strip">
      {items.map((i) => (
        <div key={i.label}>
          <span>{i.label}</span>
          <strong>{i.value}</strong>
          {i.sub ? <small>{i.sub}</small> : null}
        </div>
      ))}
    </div>
  );
}

function Amount({ value, onClick }: { value: unknown; onClick?: () => void }) {
  if (!onClick) return <>{money(value)}</>;
  return <button type="button" className="amount-link" onClick={onClick}>{money(value)}</button>;
}

function Loading({ q }: { q: { isLoading: boolean; error: unknown } }) {
  if (q.isLoading) return <p className="muted">Reading… the first look at a long period can take half a minute; the next click is instant.</p>;
  if (q.error) return <div className="notice notice-error" role="alert"><strong>{q.error instanceof Error ? q.error.message : "Could not load this breakdown."}</strong></div>;
  return null;
}

const csvCell = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
function exportCsv(name: string, header: string[], rows: unknown[][]) {
  const text = "﻿" + [header, ...rows].map((r) => r.map(csvCell).join(",")).join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

function Footer({ onExport, count }: { onExport: () => void; count: number }) {
  return (
    <footer className="drill-foot">
      <Button variant="secondary" onClick={onExport} disabled={!count}><Download size={14} /> Export detail (.csv)</Button>
      <small className="muted">{n0(count)} row(s) in this view</small>
    </footer>
  );
}

function Find({ value, set, placeholder }: { value: string; set: (v: string) => void; placeholder: string }) {
  return (
    <label className="drill-find">
      <Search size={14} />
      <input value={value} onChange={(e) => set(e.target.value)} placeholder={placeholder} aria-label={placeholder} />
    </label>
  );
}

/* ---------------------------------------------------------------------------------------------------------------------- levels */
function LevelView({ level, push }: { level: Level; push: (l: Level) => void }) {
  switch (level.kind) {
    case "sale-dates": return <SaleDates level={level} push={push} />;
    case "sale-stores": return <SaleStores level={level} push={push} />;
    case "sale-bills": return <SaleBills level={level} />;
    case "mdr": return <Mdr level={level} push={push} />;
    case "mdr-tx": return <MdrTx level={level} />;
  }
}

type SaleRow = { digital: number; cash: number; other: number; total: number; bills: number };
function SaleDates({ level, push }: { level: Extract<Level, { kind: "sale-dates" }>; push: (l: Level) => void }) {
  const q = useDrillData<{ rows: (SaleRow & { business_date: string })[]; total: SaleRow; formula: string }>("/drill/sale/dates", {});
  const [month, setMonth] = useState("");
  const [find, setFind] = useState("");
  const rows = (q.data?.rows ?? []).filter((r) => (!month || r.business_date.startsWith(month)) && (!find || r.business_date.includes(find) || dd(r.business_date).includes(find)));
  const months = [...new Set((q.data?.rows ?? []).map((r) => r.business_date.slice(0, 7)))];
  const cash = level.focus === "cash";
  const shownTotal = rows.reduce((a, r) => a + (cash ? r.cash : r.total), 0);
  const cols: Col[] = [
    { key: "business_date", title: "Business date", cell: (r) => dd(String(r["business_date"])) },
    { key: "bills", title: "Bills", cell: (r) => n0(r["bills"]) },
    { key: "digital", title: "Digital sale", cell: (r) => money(r["digital"]) },
    { key: "cash", title: "Cash sale", cell: (r) => <Amount value={r["cash"]} onClick={cash ? () => push({ kind: "sale-stores", date: String(r["business_date"]) }) : undefined} /> },
    { key: "other", title: "Gift voucher & credit notes", cell: (r) => money(r["other"]) },
    { key: "total", title: "Total sale", cell: (r) => <Amount value={r["total"]} onClick={cash ? undefined : () => push({ kind: "sale-stores", date: String(r["business_date"]) })} /> },
  ];
  return (
    <>
      <Exact value={cash ? (q.data?.total.cash ?? 0) : (q.data?.total.total ?? 0)} label={cash ? "Cash sale — whole period" : "Total sale — whole period"} formula={q.data?.formula}
        note="Click a date's amount to see its stores, then a store's amount to see its bills." />
      <Loading q={q} />
      {q.data ? (
        <>
          <div className="drill-tools">
            <h3>Date-wise {cash ? "cash" : "total"} sale ({n0(rows.length)} dates)</h3>
            <select aria-label="Month" value={month} onChange={(e) => setMonth(e.target.value)}>
              <option value="">All months</option>
              {months.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
            <Find value={find} set={setFind} placeholder="Filter date…" />
          </div>
          <Grid columns={cols} rows={rows as unknown as Row[]} rowKey={(r) => String(r["business_date"])} />
          <p className="drill-total">Shown: <b>{money(shownTotal)}</b></p>
          <Footer count={rows.length} onExport={() => exportCsv("date-wise-sale.csv", ["Business date", "Bills", "Digital sale", "Cash sale", "Gift voucher & credit notes", "Total sale"],
            rows.map((r) => [dd(r.business_date), r.bills, r.digital, r.cash, r.other, r.total]))} />
        </>
      ) : null}
    </>
  );
}

function SaleStores({ level, push }: { level: Extract<Level, { kind: "sale-stores" }>; push: (l: Level) => void }) {
  const q = useDrillData<{ rows: (SaleRow & { store: string; share_pct: number })[]; total: SaleRow }>("/drill/sale/stores", { business_date: level.date });
  const [find, setFind] = useState("");
  const rows = (q.data?.rows ?? []).filter((r) => !find || r.store.toLowerCase().includes(find.toLowerCase()));
  const cols: Col[] = [
    { key: "store", title: "Store" },
    { key: "bills", title: "Bills", cell: (r) => n0(r["bills"]) },
    { key: "digital", title: "Digital sale", cell: (r) => money(r["digital"]) },
    { key: "cash", title: "Cash sale", cell: (r) => money(r["cash"]) },
    { key: "other", title: "Gift voucher & credit notes", cell: (r) => money(r["other"]) },
    { key: "share_pct", title: "Share", cell: (r) => pct(r["share_pct"]) },
    { key: "total", title: "Store sale", cell: (r) => <Amount value={r["total"]} onClick={() => push({ kind: "sale-bills", date: level.date, store: String(r["store"]) })} /> },
  ];
  return (
    <>
      <Exact value={q.data?.total.total ?? 0} label={`Total sale on ${dd(level.date)}`} note="Click a store's amount to see its bills for this date." />
      <Loading q={q} />
      {q.data ? (
        <>
          <div className="drill-tools"><h3>Store-wise sale ({n0(rows.length)} stores)</h3><Find value={find} set={setFind} placeholder="Filter store…" /></div>
          <Grid columns={cols} rows={rows as unknown as Row[]} rowKey={(r) => String(r["store"])} />
          <Footer count={rows.length} onExport={() => exportCsv(`store-wise-sale-${level.date}.csv`, ["Store", "Bills", "Digital sale", "Cash sale", "Gift voucher & credit notes", "Share %", "Store sale"],
            rows.map((r) => [r.store, r.bills, r.digital, r.cash, r.other, r.share_pct.toFixed(2), r.total]))} />
        </>
      ) : null}
    </>
  );
}

function SaleBills({ level }: { level: Extract<Level, { kind: "sale-bills" }> }) {
  const q = useDrillData<{ rows: Row[]; total: number; note: string }>("/drill/sale/bills", { business_date: level.date, target_store: level.store });
  const [channel, setChannel] = useState("all");
  const [find, setFind] = useState("");
  const rows = (q.data?.rows ?? []).filter((r) => (channel === "all" || r["channel"] === channel) && (!find || String(r["bill_no"]).toLowerCase().includes(find.toLowerCase())));
  const cols: Col[] = [
    { key: "bill_no", title: "Bill no" }, { key: "site_ref", title: "Site reference" }, { key: "bill_time", title: "Time" }, { key: "mop", title: "MOP" },
    { key: "created_by", title: "Cashier" }, { key: "reference", title: "Gateway reference" },
    { key: "status", title: "Status", cell: (r) => <span className={r["status"] === "Not matched" ? "bad-text" : ""}>{String(r["status"])}</span> },
    { key: "amount", title: "Amount", cell: (r) => money(r["amount"]) },
  ];
  return (
    <>
      <Exact value={q.data?.total ?? 0} label={`${level.store} on ${dd(level.date)}`} note={q.data?.note} />
      <Loading q={q} />
      {q.data ? (
        <>
          <div className="drill-tools">
            <h3>Bill-wise POS data ({n0(rows.length)} lines)</h3>
            <div className="drill-seg" role="group" aria-label="Channel">
              {["all", "cash", "upi", "card"].map((c) => (
                <button key={c} type="button" className={channel === c ? "on" : ""} onClick={() => setChannel(c)}>{c === "all" ? "All" : c === "upi" ? "UPI" : c[0].toUpperCase() + c.slice(1)}</button>
              ))}
            </div>
            <Find value={find} set={setFind} placeholder="Filter bill no…" />
          </div>
          <Grid columns={cols} rows={rows} rowKey={(r, i) => `${r["bill_no"]}-${i}`} />
          <Footer count={rows.length} onExport={() => exportCsv(`bills-${level.store}-${level.date}.csv`, ["Bill no", "Site reference", "Time", "MOP", "Cashier", "Gateway reference", "Status", "Channel", "Amount"],
            rows.map((r) => [r["bill_no"], r["site_ref"], r["bill_time"], r["mop"], r["created_by"], r["reference"], r["status"], r["channel"], r["amount"]]))} />
        </>
      ) : null}
    </>
  );
}

type MdrSummary = { gross: number; mdr: number; gst: number; mdr_plus_gst: number; net: number; stores: number; transactions: number; mdr_pct: number };
function MdrStrip({ s }: { s: MdrSummary }) {
  return (
    <Strip items={[
      { label: "Gross settled", value: money(s.gross), sub: `${n0(s.transactions)} transactions` },
      { label: "Blended MDR", value: pct(s.mdr_pct), sub: "MDR ÷ gross" },
      { label: "MDR charges + GST", value: money(s.mdr_plus_gst), sub: `MDR ${money(s.mdr)} · GST ${money(s.gst)}` },
      { label: "Net settled", value: money(s.net), sub: "after MDR and GST" },
    ]} />
  );
}

function Mdr({ level, push }: { level: Extract<Level, { kind: "mdr" }>; push: (l: Level) => void }) {
  const q = useDrillData<{ rows: Row[]; summary: MdrSummary; notes: string[]; basis: string }>("/drill/mdr", { mode: level.mode });
  const [find, setFind] = useState("");
  const rows = (q.data?.rows ?? []).filter((r) => !find || String(r["store"]).toLowerCase().includes(find.toLowerCase()));
  const digital = level.mode === "digital";
  const open = (store: string) => push({ kind: "mdr-tx", mode: level.mode, store });
  const cols: Col[] = [
    { key: "store", title: "Store", cell: (r) => <button type="button" className="amount-link" onClick={() => open(String(r["store"]))}>{String(r["store"])}</button> },
    { key: "transactions", title: "Transactions", cell: (r) => n0(r["transactions"]) },
    { key: "channels", title: "Channels" },
    ...(digital ? ([{ key: "upi_gross", title: "UPI", cell: (r) => money(r["upi_gross"]) }, { key: "card_gross", title: "Card", cell: (r) => money(r["card_gross"]) }] as Col[]) : []),
    { key: "gross", title: digital ? "Total digital" : `${MODE_NAME[level.mode]} sale`, cell: (r) => <Amount value={r["gross"]} onClick={() => open(String(r["store"]))} /> },
    { key: "mdr_pct", title: "MDR %", cell: (r) => pct(r["mdr_pct"]) },
    { key: "mdr", title: "MDR charges", cell: (r) => money(r["mdr"]) },
    { key: "gst", title: "GST", cell: (r) => money(r["gst"]) },
    { key: "net", title: "Net settled", cell: (r) => money(r["net"]) },
  ];
  return (
    <>
      <Exact value={q.data?.summary.gross ?? 0} label={`${MODE_NAME[level.mode]} — gross settled by the gateways`} note={q.data?.basis} />
      <Loading q={q} />
      {q.data ? (
        <>
          <MdrStrip s={q.data.summary} />
          {q.data.notes.map((n, i) => <p key={i} className="muted"><Info size={14} /> {n}</p>)}
          <div className="drill-tools"><h3>Top stores by {MODE_NAME[level.mode].toLowerCase()} ({n0(rows.length)} stores)</h3><Find value={find} set={setFind} placeholder="Filter store…" /></div>
          <Grid columns={cols} rows={rows} rowKey={(r) => String(r["store"])} />
          <Footer count={rows.length} onExport={() => exportCsv(`${level.mode}-store-wise-mdr.csv`,
            ["Store", "Transactions", "Channels", ...(digital ? ["UPI", "Card"] : []), "Gross settled", "MDR %", "MDR charges", "GST", "Net settled"],
            rows.map((r) => [r["store"], r["transactions"], r["channels"], ...(digital ? [r["upi_gross"], r["card_gross"]] : []), r["gross"], Number(r["mdr_pct"]).toFixed(4), r["mdr"], r["gst"], r["net"]]))} />
        </>
      ) : null}
    </>
  );
}

function MdrTx({ level }: { level: Extract<Level, { kind: "mdr-tx" }> }) {
  const q = useDrillData<{ rows: Row[]; total: number; truncated: boolean; summary: MdrSummary }>("/drill/mdr/transactions", { mode: level.mode, target_store: level.store });
  const [find, setFind] = useState("");
  const [page, setPage] = useState(0);
  const all = (q.data?.rows ?? []).filter((r) => !find || String(r["txn_id"]).toLowerCase().includes(find.toLowerCase()));
  const per = 200;
  const rows = all.slice(page * per, page * per + per);
  const cols: Col[] = [
    { key: "business_date", title: "Date", cell: (r) => dd(String(r["business_date"])) }, { key: "channel", title: "Channel" }, { key: "txn_id", title: "Transaction id" },
    { key: "gross", title: "Gross", cell: (r) => money(r["gross"]) }, { key: "mdr", title: "MDR", cell: (r) => money(r["mdr"]) },
    { key: "gst", title: "GST", cell: (r) => money(r["gst"]) }, { key: "net", title: "Net settled", cell: (r) => money(r["net"]) },
  ];
  return (
    <>
      <Exact value={q.data?.summary.gross ?? 0} label={`${level.store} — ${MODE_NAME[level.mode]} gross settled`} />
      <Loading q={q} />
      {q.data ? (
        <>
          <MdrStrip s={q.data.summary} />
          {q.data.truncated ? <p className="muted"><Info size={14} /> {n0(q.data.total)} transactions in the period; the first 20,000 are listed. The totals above cover all of them.</p> : null}
          <div className="drill-tools"><h3>Transactions ({n0(all.length)})</h3><Find value={find} set={(v) => { setFind(v); setPage(0); }} placeholder="Filter transaction id…" /></div>
          <Grid columns={cols} rows={rows} rowKey={(r, i) => `${r["txn_id"]}-${page}-${i}`} />
          {all.length > per ? (
            <div className="drill-pager">
              <Button variant="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</Button>
              <span>{page * per + 1}–{Math.min(all.length, page * per + per)} of {n0(all.length)}</span>
              <Button variant="secondary" disabled={(page + 1) * per >= all.length} onClick={() => setPage(page + 1)}>Next</Button>
            </div>
          ) : null}
          <Footer count={all.length} onExport={() => exportCsv(`${level.mode}-${level.store}-transactions.csv`, ["Date", "Gateway", "Channel", "Transaction id", "Gross", "MDR", "GST", "Net settled"],
            all.map((r) => [r["business_date"], r["gateway"], r["channel"], r["txn_id"], r["gross"], r["mdr"], r["gst"], r["net"]]))} />
        </>
      ) : null}
    </>
  );
}
