import { Fragment, createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, X, ChevronRight, ArrowLeft, Calculator, Info, Search } from "lucide-react";
import { api, params, money, fullRupees, croreText, displayDate, type Row } from "../lib/api";
import { useUnit } from "../lib/unit";
import { useWorkspace } from "./Workspace";
import { Button } from "./ui";
import { Grid, type Col } from "./screens/shared";

/* ------------------------------------------------------------------------------------------------------------------------------
 * Click an amount on the Summary and a panel opens with what is behind it:
 *   Sale ......... date-wise  ->  store-wise (that date)  ->  bill-wise (that store, that date)
 *   Card / UPI / Total digital ... store-wise top users with the gateways' MDR and GST  ->  that store's transactions
 * Every figure is read from tables the engine already wrote (api_v2_drill.py); this file only draws it. Nothing is written from here.
 * ---------------------------------------------------------------------------------------------------------------------------- */
export type SaleFocus = "total" | "cash" | "digital" | "gift_voucher" | "credit_note_issued" | "credit_note_received";
export type Level =
  | { kind: "sale-dates"; focus: SaleFocus }
  | { kind: "sale-stores"; date: string; focus?: SaleFocus }
  | { kind: "sale-bills"; date: string; store: string; focus?: SaleFocus }
  | { kind: "panel"; panel: string; query: Record<string, string>; crumb?: string }
  | { kind: "mdr"; mode: "card" | "upi" | "digital" }
  | { kind: "mdr-tx"; mode: "card" | "upi" | "digital"; store: string };

const MODE_NAME = { card: "Card", upi: "UPI", digital: "Total digital" } as const;
const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
const pct = (v: unknown) => `${Number(v ?? 0).toFixed(2)}%`;
const dd = (iso: string) => displayDate(iso) ?? iso;

const FOCUS_NAME: Record<SaleFocus, string> = { total: "Total sale", cash: "Cash sale", digital: "Digital sale", gift_voucher: "Gift voucher redeemed", credit_note_issued: "Credit notes issued", credit_note_received: "Credit notes received" };
const PANEL_NAME: Record<string, string> = { bill: "Bill", txn: "Transaction", collected: "Collected", "open-bills": "Open bills", manual: "Manual matches", refunds: "Refunds", "unmapped-txns": "Unmapped transactions",
  cash: "Cash book", "store-days": "Day by day", "store-day": "Store-day", "day-bills": "Bills", vouchers: "Vouchers", slips: "CMS slips", tasks: "Store tasks" };
const title = (l: Level) =>
  l.kind === "panel" ? (l.crumb ?? PANEL_NAME[l.panel] ?? "Detail")
  : l.kind === "sale-dates" ? `${FOCUS_NAME[l.focus]} — date-wise`
  : l.kind === "sale-stores" ? `Store-wise sale — ${dd(l.date)}`
  : l.kind === "sale-bills" ? `Bill-wise — ${l.store} · ${dd(l.date)}`
  : l.kind === "mdr" ? `${MODE_NAME[l.mode]} — store-wise & MDR charges`
  : `${l.store} — ${MODE_NAME[l.mode]} transactions`;
const crumb = (l: Level) =>
  l.kind === "panel" ? (l.crumb ?? PANEL_NAME[l.panel] ?? "Detail") : l.kind === "sale-dates" ? FOCUS_NAME[l.focus] : l.kind === "sale-stores" ? dd(l.date) : l.kind === "sale-bills" ? l.store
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
  return useQuery({ queryKey: ["screen", "drill", path, params(filter, extra)], queryFn: ({ signal }) => api<T>(`${path}?${params(filter, extra)}`, { signal }), retry: false });
}

/** The panel's headline figure: ONE amount, in the unit the Rs / Cr switch is on (crore, or the exact rupee figure). The exact rupees are always
 * available on hover, so the figure is never shown twice and never loses its exact value. */
function Exact({ value, label, formula, note }: { value: number; label: string; formula?: string; note?: string }) {
  const unit = useUnit();
  return (
    <section className="drill-exact">
      <div>
        <span>{label}</span>
        <strong title={fullRupees(value)}>{unit === "crore" ? croreText(value) : fullRupees(value)}</strong>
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

type Bifurcation = { formula: string; included: { key: string; label: string; amount: number }[]; total: number; excluded: { key: string; label: string; amount: number }[]; note: string };

/** Total sale split into its parts (2026-12-07): the two lines that ARE added (digital, cash) and the three that are shown beside it and NOT added
 * (gift voucher redeemed, credit note received, credit note issued). A line with an amount opens its own date-wise breakdown. */
function SaleBifurcation({ b, push, label }: { b: Bifurcation; push?: (l: Level) => void; label: string }) {
  const open = (key: string) => (push ? () => push({ kind: "sale-dates", focus: key as SaleFocus }) : undefined);
  const share = (v: number) => (b.total ? `${((v / b.total) * 100).toFixed(1)}%` : "");
  return (
    <section className="drill-bif" aria-label={`${label}: what it is made of`}>
      <div className="bif-group">
        {b.included.map((l) => (
          <div className="bif-row" key={l.key}>
            <span className="bif-badge bif-plus" aria-hidden>+</span>
            <span className="bif-label">{l.label}</span>
            <span className="bif-share">{share(l.amount)}</span>
            <span className="bif-amount"><Amount value={l.amount} onClick={l.amount ? open(l.key) : undefined} /></span>
          </div>
        ))}
      </div>
      <div className="bif-row bif-total">
        <span className="bif-badge bif-equals" aria-hidden>=</span>
        <span className="bif-label">Total sale</span>
        <span className="bif-share" />
        <span className="bif-amount">{money(b.total)}</span>
      </div>
      <div className="bif-memo">
        <div className="bif-memo-head"><span>Not added into Total sale</span></div>
        {b.excluded.map((l) => (
          <div className="bif-row bif-excluded" key={l.key}>
            <span className="bif-badge bif-dot" aria-hidden />
            <span className="bif-label">{l.label}</span>
            <span className="bif-share" />
            <span className={`bif-amount${l.amount < 0 ? " bif-negative" : ""}`}><Amount value={l.amount} onClick={l.amount ? open(l.key) : undefined} /></span>
          </div>
        ))}
      </div>
    </section>
  );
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
    case "sale-bills": return <SaleBills level={level} push={push} />;
    case "panel": return <PanelView level={level} push={push} />;
    case "mdr": return <Mdr level={level} push={push} />;
    case "mdr-tx": return <MdrTx level={level} push={push} />;
  }
}

type SaleRow = { digital: number; cash: number; other: number; total: number; bills: number; gift_voucher: number; credit_note_issued: number; credit_note_received: number };
function SaleDates({ level, push }: { level: Extract<Level, { kind: "sale-dates" }>; push: (l: Level) => void }) {
  const q = useDrillData<{ rows: (SaleRow & { business_date: string })[]; total: SaleRow; formula: string; bifurcation?: Bifurcation }>("/drill/sale/dates", {});
  const [month, setMonth] = useState("");
  const [find, setFind] = useState("");
  const rows = (q.data?.rows ?? []).filter((r) => (!month || r.business_date.startsWith(month)) && (!find || r.business_date.includes(find) || dd(r.business_date).includes(find)));
  const months = [...new Set((q.data?.rows ?? []).map((r) => r.business_date.slice(0, 7)))];
  const focus = level.focus;
  const fk = focus === "total" ? "total" : focus === "cash" ? "cash" : focus === "digital" ? "digital" : focus;
  const val = (r: Record<string, unknown>) => Number(r[fk] ?? 0);
  const shownTotal = rows.reduce((a, r) => a + val(r as unknown as Record<string, unknown>), 0);
  const nextStores = (r: Row) => push({ kind: "sale-stores", date: String(r["business_date"]), focus });
  const link = (k: string, lab: string): Col => ({ key: k, title: lab, cell: (r) => <Amount value={r[k]} onClick={fk === k ? () => nextStores(r) : undefined} /> });
  const cols: Col[] = [
    { key: "business_date", title: "Business date", cell: (r) => dd(String(r["business_date"])) },
    { key: "bills", title: "Bills", cell: (r) => n0(r["bills"]) },
    link("digital", "Digital sale"), link("cash", "Cash sale"),
    link("total", "Total sale"),
    ...(["gift_voucher", "credit_note_issued", "credit_note_received"].includes(fk) ? [link(fk, FOCUS_NAME[focus])] : []),
  ];
  return (
    <>
      {focus === "total" && q.data?.bifurcation ? (
        // the bifurcation below already states the Total sale figure, so the separate headline card is not drawn for it
        <SaleBifurcation b={q.data.bifurcation} push={push} label="Total sale" />
      ) : (
        <Exact value={Number((q.data?.total as unknown as Record<string, number> | undefined)?.[fk] ?? 0)} label={`${FOCUS_NAME[focus]} — whole period`}
          note="Click a date's amount to see its stores, then a store's amount to see its bills." />
      )}
      <Loading q={q} />
      {q.data ? (
        <>
          <div className="drill-tools">
            <select aria-label="Month" value={month} onChange={(e) => setMonth(e.target.value)}>
              <option value="">All months</option>
              {months.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
            <Find value={find} set={setFind} placeholder="Filter date…" />
          </div>
          <Grid columns={cols} rows={rows as unknown as Row[]} rowKey={(r) => String(r["business_date"])} />
          <p className="drill-total">Shown: <b>{money(shownTotal)}</b></p>
          <Footer count={rows.length} onExport={() => exportCsv("date-wise-sale.csv", ["Business date", "Bills", "Digital sale", "Cash sale", "Total sale"],
            rows.map((r) => [dd(r.business_date), r.bills, r.digital, r.cash, r.total]))} />
        </>
      ) : null}
    </>
  );
}

function SaleStores({ level, push }: { level: Extract<Level, { kind: "sale-stores" }>; push: (l: Level) => void }) {
  const focus: SaleFocus = level.focus ?? "total";
  const q = useDrillData<{ rows: (SaleRow & { store: string; cluster: string; share_pct: number })[]; total: SaleRow; bifurcation?: Bifurcation }>("/drill/sale/stores", { business_date: level.date });
  const [find, setFind] = useState("");
  // the filter finds a store code or a cluster name
  const rows = (q.data?.rows ?? []).filter((r) => !find || r.store.toLowerCase().includes(find.toLowerCase()) || String(r.cluster ?? "").toLowerCase().includes(find.toLowerCase()));
  const cols: Col[] = [
    { key: "store", title: "Store" },
    { key: "cluster", title: "Cluster" },
    { key: "bills", title: "Bills", cell: (r) => n0(r["bills"]) },
    { key: "digital", title: "Digital sale", cell: (r) => <Amount value={r["digital"]} onClick={focus === "digital" ? () => push({ kind: "sale-bills", date: level.date, store: String(r["store"]), focus }) : undefined} /> },
    { key: "cash", title: "Cash sale", cell: (r) => <Amount value={r["cash"]} onClick={focus === "cash" ? () => push({ kind: "sale-bills", date: level.date, store: String(r["store"]), focus }) : undefined} /> },
    { key: "share_pct", title: "Share", cell: (r) => pct(r["share_pct"]) },
    { key: "total", title: "Store sale", cell: (r) => <Amount value={r["total"]} onClick={focus === "total" ? () => push({ kind: "sale-bills", date: level.date, store: String(r["store"]), focus }) : undefined} /> },
    ...(["gift_voucher", "credit_note_issued", "credit_note_received"].includes(focus)
      ? [{ key: "other", title: FOCUS_NAME[focus], cell: (r: Row) => <Amount value={r["other"]} onClick={() => push({ kind: "sale-bills", date: level.date, store: String(r["store"]), focus })} /> } as Col]
      : []),
  ];
  return (
    <>
      <Exact value={Number((q.data?.total as unknown as Record<string, number> | undefined)?.[focus === "gift_voucher" || focus === "credit_note_issued" || focus === "credit_note_received" ? focus : focus] ?? 0)} label={`${FOCUS_NAME[focus]} on ${dd(level.date)}`} note="Click a store's amount to see its bills for this date." />
      {focus === "total" && q.data?.bifurcation ? <SaleBifurcation b={q.data.bifurcation} label={`Total sale on ${dd(level.date)}`} /> : null}
      <Loading q={q} />
      {q.data ? (
        <>
          <div className="drill-tools"><h3>Store-wise sale ({n0(rows.length)} stores)</h3><Find value={find} set={setFind} placeholder="Filter store or cluster…" /></div>
          <Grid columns={cols} rows={rows as unknown as Row[]} rowKey={(r) => String(r["store"])} />
          <Footer count={rows.length} onExport={() => exportCsv(`store-wise-sale-${level.date}.csv`, ["Store", "Cluster", "Bills", "Digital sale", "Cash sale", "Share %", "Store sale"],
            rows.map((r) => [r.store, r.cluster, r.bills, r.digital, r.cash, r.share_pct.toFixed(2), r.total]))} />
        </>
      ) : null}
    </>
  );
}

function SaleBills({ level, push }: { level: Extract<Level, { kind: "sale-bills" }>; push: (l: Level) => void }) {
  const bucket = level.focus && level.focus !== "total" ? level.focus : "";
  const q = useDrillData<{ rows: Row[]; total: number; note: string }>("/drill/sale/bills", { business_date: level.date, target_store: level.store, bucket });
  const [channel, setChannel] = useState("all");
  const [find, setFind] = useState("");
  const rows = (q.data?.rows ?? []).filter((r) => (channel === "all" || r["channel"] === channel) && (!find || String(r["bill_no"]).toLowerCase().includes(find.toLowerCase())));
  const cols: Col[] = [
    { key: "bill_no", title: "Bill no", cell: (r) => <button type="button" className="amount-link" onClick={() => push({ kind: "panel", panel: "bill", query: { bill_no: String(r["bill_no"]), business_date: level.date, store: level.store }, crumb: String(r["bill_no"]) })}>{String(r["bill_no"])}</button> }, { key: "site_ref", title: "Site reference" }, { key: "bill_time", title: "Time" }, { key: "mop", title: "MOP" },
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

function MdrTx({ level, push }: { level: Extract<Level, { kind: "mdr-tx" }>; push: (l: Level) => void }) {
  const q = useDrillData<{ rows: Row[]; total: number; truncated: boolean; summary: MdrSummary }>("/drill/mdr/transactions", { mode: level.mode, target_store: level.store });
  const [find, setFind] = useState("");
  const [page, setPage] = useState(0);
  const all = (q.data?.rows ?? []).filter((r) => !find || String(r["txn_id"]).toLowerCase().includes(find.toLowerCase()));
  const per = 200;
  const rows = all.slice(page * per, page * per + per);
  const cols: Col[] = [
    { key: "business_date", title: "Date", cell: (r) => dd(String(r["business_date"])) }, { key: "channel", title: "Channel" },
    { key: "txn_id", title: "Transaction id", cell: (r) => <button type="button" className="amount-link" onClick={() => push({ kind: "panel", panel: "txn", query: { gateway: String(r["gateway"]), ref: String(r["txn_id"]) }, crumb: String(r["txn_id"]) })}>{String(r["txn_id"])}</button> },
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


/* ---------------------------------------------------------------------------------------------------------------------- generic panel (api_v2_drill2.py) */
type PLink = { panel: string; query: Record<string, string> } | { level: Level };
type PCol = { key: string; title: string; type: "text" | "money" | "int" | "date" | "pct"; link?: PLink | null; link_field?: string };
type PBreak = { label: string; sublabel?: string; amount?: number; count?: number; share_pct?: number; text?: string; link?: PLink | null };
type PanelData = {
  title: string; crumb: string; exact?: { label: string; value: number } | null; formula?: string | null; note?: string | null; strip: { label: string; value: string | number; sub?: string }[];
  breakdown?: { title: string; rows: PBreak[] } | null;
  table?: { title: string; columns: PCol[]; rows: Row[]; total?: number | null; truncated: boolean; count: number } | null; export: string;
};

function resolve(l: PLink | null | undefined, row: Row | null): Level | null {
  if (!l) return null;
  if ("level" in l) return l.level;
  const query: Record<string, string> = {};
  for (const [k, v] of Object.entries(l.query)) query[k] = v.startsWith("$") ? String(row?.[v.slice(1)] ?? "") : v;
  return { kind: "panel", panel: l.panel, query, crumb: query["bill_no"] || query["ref"] || query["store"] || undefined };
}

function PanelView({ level, push }: { level: Extract<Level, { kind: "panel" }>; push: (l: Level) => void }) {
  const q = useDrillData<PanelData>(`/drill/p/${level.panel}`, level.query);
  const [find, setFind] = useState("");
  const d = q.data;
  const tbl = d?.table;
  const needle = find.trim().toLowerCase();
  const rows = (tbl?.rows ?? []).filter((r) => !needle || Object.values(r).some((v) => typeof v === "string" && v.toLowerCase().includes(needle)));
  const text = (c: PCol, v: unknown) => (v === null || v === undefined || v === "" ? "—" : c.type === "date" ? dd(String(v)) : c.type === "int" ? n0(v) : c.type === "pct" ? pct(v) : String(v));
  const cols: Col[] = (tbl?.columns ?? []).map((c) => ({
    key: c.key, title: c.title,
    cell: (r) => {
      const target = resolve((c.link_field ? (r[c.link_field] as PLink | null) : c.link) ?? null, r);
      const shown = c.type === "money" ? money(r[c.key]) : text(c, r[c.key]);
      if (!target || r[c.key] === null || r[c.key] === "") return <>{shown}</>;
      return <button type="button" className="amount-link" onClick={() => push(target)}>{shown}</button>;
    },
  }));
  return (
    <>
      <Loading q={q} />
      {d ? (
        <>
          <h3 className="drill-title">{d.title}</h3>
          {d.exact ? <Exact value={d.exact.value} label={d.exact.label} formula={d.formula ?? undefined} note={d.note ?? undefined} /> : (d.note ? <p className="muted"><Info size={14} /> {d.note}</p> : null)}
          {d.strip.length ? <Strip items={d.strip.map((s) => ({ label: s.label, value: typeof s.value === "number" ? money(s.value) : s.value, sub: s.sub }))} /> : null}
          {d.breakdown?.rows.length ? (
            <section className="drill-break">
              <h3>{d.breakdown.title}</h3>
              {d.breakdown.rows.map((b, i) => {
                const target = resolve(b.link, null);
                return (
                  <div key={i} className="drill-break-row">
                    <span>{b.label}{b.sublabel ? <small className="muted"> · {b.sublabel}</small> : null}</span>
                    <span>{b.count !== undefined ? <small className="muted">{n0(b.count)} · </small> : null}{b.share_pct !== undefined ? <small className="muted">{b.share_pct.toFixed(1)}% · </small> : null}
                      {b.text !== undefined ? <b>{b.text}</b> : target ? <button type="button" className="amount-link" onClick={() => push(target)}>{money(b.amount)}</button> : <b>{money(b.amount)}</b>}</span>
                  </div>
                );
              })}
            </section>
          ) : null}
          {tbl ? (
            <>
              <div className="drill-tools"><h3>{tbl.title} ({n0(tbl.count)})</h3><Find value={find} set={setFind} placeholder="Filter…" /></div>
              <Grid columns={cols} rows={rows} rowKey={(r, i) => `${i}-${String(r[tbl.columns[0]?.key] ?? "")}`} />
              {tbl.truncated ? <p className="muted"><Info size={14} /> The first {n0(tbl.rows.length)} of {n0(tbl.count)} rows are listed; the total above covers all of them.</p> : null}
              {tbl.total !== null && tbl.total !== undefined ? <p className="drill-total">Total: <b>{money(tbl.total)}</b></p> : null}
              <Footer count={rows.length} onExport={() => exportCsv(`${d.export}.csv`, tbl.columns.map((c) => c.title), rows.map((r) => tbl.columns.map((c) => r[c.key])))} />
            </>
          ) : null}
        </>
      ) : null}
    </>
  );
}
