import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { CircleCheck, Download, FileText, Landmark, ReceiptText } from "lucide-react";
import { toast } from "sonner";
import { apiQuery, download, money, params, type Row, type Summary } from "../../lib/api";
import { summaryTablesPath } from "../../lib/paths";
import { useWorkspace } from "../Workspace";
import { useUiState, useResetOnChange } from "../../lib/uiState";
import { Button, Skeleton, SkeletonCards } from "../ui";
import { Collapsible, Grid, Pager } from "./shared";
import { DashCard } from "./DashCard";
import { useDrill, type Level } from "../Drill";

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");

type Count = { count: number; value: number };
type Tables = {
  bills: Record<"open" | "auto" | "manual" | "total", Count>;
  bills_ok: boolean;
  bills_difference: number;
  bills_agree: boolean;
  exception_bills_n: number;
  merged_bill_lines: number;
  txns: Record<string, number>;
  txns_ok: boolean;
  txns_difference: number;
  unmapped_agrees: boolean;
  exception_txns_n: number;
  merged_txn_rows: number;
};

/** The tables below the cards: the matrix controls, and the matched bills in a dock card. The store-wise sale-and-cash sheet by date is on Cash Position (ByDateSheet.tsx) and the controls in full are on Masters (DataNotes.tsx). The cash statements are the
 * Cash Position card (CashPositionCard.tsx). */
export function SummaryTables({ data }: { data: Summary }) {
  return (
    <>
      <MatrixControls data={data} />
      <div className="dock">
        <Matched />
      </div>
    </>
  );
}

/* ---------------------------------------------------------------- bills and transactions, two-sided */
function StripLink({ value, text, to }: { value: unknown; text: string; to: Level }) {
  const drill = useDrill();
  if (!Number(value)) return <>{text}</>;
  return <button type="button" className="amount-link" title="Click to see what is behind this" onClick={() => drill.open(to)}>{text}</button>;
}

/** The two-sided bills / settlement-transactions tables. Shown beside the Cash Position card on Summary (SummaryView.tsx). */
export function MatchStrip() {
  const { filter } = useWorkspace();
  const { data } = useQuery(apiQuery<Tables>(summaryTablesPath(filter)));
  if (!data) return <SkeletonCards count={2} label="Reading the bills and transactions" />;
  const b = data.bills;
  const t = data.txns;
  const pnl = (name: string, query: Record<string, string>, crumb: string): Level => ({ kind: "panel", panel: name, query, crumb });
  const billRows: [string, Count, Level][] = [
    ["Open (unmatched)", b.open, pnl("open-bills", {}, "Open bills")],
    ["Closed — auto matched", b.auto, pnl("collected", { mode: "digital", source: "system" }, "Auto matched")],
    ["Closed — manually matched", b.manual, pnl("manual", {}, "Manual matches")],
    ["Total", b.total, { kind: "sale-dates", focus: "digital" }],
  ];
  const txnRows: [string, number, number, Level][] = [
    ["Unmapped (open)", t["unmapped_n"], t["unmapped_v"], pnl("unmapped-txns", {}, "Unmapped transactions")],
    ["Mapped to bill — auto", t["auto_n"], t["auto_v"], { kind: "mdr", mode: "digital" }],
    ["Mapped to bill — manual", t["manual_n"], t["manual_v"], pnl("manual", {}, "Manual matches")],
    ["Refunded to customer", t["refunded_n"], t["refunded_v"], pnl("refunds", {}, "Refunds")],
    ["Total", t["total_n"], t["total_v"], { kind: "mdr", mode: "digital" }],
  ];
  return (
    <DashCard title="POS sale bills and settlement transactions" icon={ReceiptText} tone="teal" className="matchstrip-card">
      <div className="matchstrip-grid">
        <div className="cashpos-panel">
          <h3>
            <FileText size={14} aria-hidden /> POS sale bills
          </h3>
          <div className="strip-scroll">
          <table className="strip strip-card">
            <thead>
              <tr>
                <th />
                <th>Count</th>
                <th>Value</th>
              </tr>
            </thead>
            <tbody>
              {billRows.map(([l, v, to], i) => (
                <tr key={l} className={i === billRows.length - 1 ? "strip-total" : ""}>
                  <td>{l}</td>
                  <td className="numeric"><StripLink value={v.count} text={n0(v.count)} to={to} /></td>
                  <td className="numeric"><StripLink value={v.value} text={money(v.value)} to={to} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          {!data.bills_ok ? (
            <div className="alert alert-danger" role="alert">
              <b>MISMATCH</b> (bills): open + auto closed + manual closed differs from the total by {n0(data.bills_difference)}.
            </div>
          ) : null}
          {!data.bills_agree ? (
            <div className="alert alert-danger" role="alert">
              <b>MISMATCH</b>: {n0(b.open.count)} open bill lines but {n0(data.exception_bills_n)} exception bills + {n0(data.merged_bill_lines)} merged lines.
            </div>
          ) : null}
        </div>
        <div className="cashpos-panel">
          <h3>
            <Landmark size={14} aria-hidden /> Settlement transactions
          </h3>
          <div className="strip-scroll">
          <table className="strip strip-card">
            <thead>
              <tr>
                <th />
                <th>Count</th>
                <th>Value</th>
              </tr>
            </thead>
            <tbody>
              {txnRows.map(([l, n, v, to], i) => (
                <tr key={l} className={i === txnRows.length - 1 ? "strip-total" : ""}>
                  <td>{l}</td>
                  <td className="numeric"><StripLink value={n} text={n0(n)} to={to} /></td>
                  <td className="numeric"><StripLink value={v} text={money(v)} to={to} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          {!data.txns_ok ? (
            <div className="alert alert-danger" role="alert">
              <b>MISMATCH</b> (transactions): auto + manual + refunded + unmapped differs from the total by {n0(data.txns_difference)}.
            </div>
          ) : null}
          {!data.unmapped_agrees ? (
            <div className="alert alert-danger" role="alert">
              <b>MISMATCH</b>: {n0(t["unmapped_n"])} unmapped transactions but {n0(data.exception_txns_n)} exception transactions + {n0(data.merged_txn_rows)} merged.
            </div>
          ) : null}
        </div>
      </div>
    </DashCard>
  );
}

/* ---------------------------------------------------------------- matched bills */
function Matched() {
  const { filter } = useWorkspace();
  const [open] = useUiState<boolean>("summary.section.matched", false);
  const [offset, setOffset] = useUiState<number>("summary.matched.offset", 0);
  // only a CHANGE of the filter returns to page 1 (a restored page stays; a filter changed while away still resets it)
  useResetOnChange(JSON.stringify(filter), () => setOffset(0), "summary.seenFilter");
  const { data } = useQuery({ ...apiQuery<{ rows: Row[]; total: number }>(`/summary/matched?${params(filter, { offset, limit: 50 })}`, open), placeholderData: keepPreviousData });
  return (
    <Collapsible card icon={CircleCheck} title="Matched bills" meta={data ? `${n0(data.total)} matched bill lines` : "Bills closed by the system or by a person, with the transaction that paid them"} stateKey="summary.section.matched">
      <div className="toolbar-actions">
        <Button variant="secondary" onClick={() => download(`/summary/matched/export?${params(filter)}`).catch((e) => toast.error(String(e.message ?? e)))}>
          <Download size={15} />
          Export every matched bill
        </Button>
      </div>
      {data ? (
        <>
          <Grid
            columns={[
              { key: "date" },
              { key: "store" },
              { key: "bill_no", title: "Bill no" },
              { key: "mop", title: "MOP" },
              { key: "amount" },
              { key: "gateway" },
              { key: "transaction_id", title: "Transaction id" },
              { key: "txn_date", title: "Txn date" },
              { key: "lag", title: "Lag (days)", cell: (r) => (Number(r["lag"]) ? `⚠ ${r["lag"]}` : String(r["lag"] ?? 0)) },
              { key: "match_source", title: "Matched by" },
            ]}
            rows={data.rows}
            rowKey={(r, i) => `${r["bill_no"]}-${r["mop"]}-${i}`}
            empty="No matched bills in this selection."
          />
          <Pager offset={offset} total={data.total} setOffset={setOffset} />
        </>
      ) : (
        <Skeleton rows={8} height={18} label="Reading the matched bills" />
      )}
    </Collapsible>
  );
}

/* ---------------------------------------------------------------- the matrix controls (loud when one fails) */
/** A failed Particulars-matrix control is loud and never inside a collapsed card. */
function MatrixControls({ data }: { data: Summary }) {
  const matrixControls = (Array.isArray(data.matrix["controls"]) ? data.matrix["controls"] : []) as unknown[][];
  const matrixFailed = matrixControls.filter((x) => Array.isArray(x) && x[1] === false);
  return (
    <>
      {matrixFailed.map((x, i) => (
        <div key={i} className="alert alert-danger" role="alert">
          <b>Particulars-matrix control does not hold:</b> {String(x[0])} — {String(x[2])}
        </div>
      ))}
    </>
  );
}
