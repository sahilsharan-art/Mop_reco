import { Building2, Store, Wallet } from "lucide-react";
import { money, type Row } from "../../lib/api";
import { floorReceivable } from "../../lib/summaryCards";
import { useDrill, type Level } from "../Drill";
import { DashCard } from "./DashCard";

const cashPanel = (metric: string, crumb: string): Level => ({ kind: "panel", panel: "cash", query: { metric }, crumb });

function Line({ label, value, sign, to }: { label: string; value: unknown; sign?: string; to?: Level }) {
  const drill = useDrill();
  return (
    <div className="stmt-line">
      <span>
        {sign ? <b className="stmt-sign">{sign}</b> : null}
        {label}
      </span>
      {to && Number(value) !== 0 ? (
        <button type="button" className="amount-link numeric" title="Click to see what is behind this amount" onClick={() => drill.open(to)}>{money(value)}</button>
      ) : (
        <b className="numeric">{money(value)}</b>
      )}
    </div>
  );
}

function ResultAmount({ value, to }: { value: unknown; to: Level }) {
  const drill = useDrill();
  if (!Number(value)) return <b className="numeric">{money(value)}</b>;
  return <button type="button" className="amount-link numeric" title="Click to see what is behind this amount" onClick={() => drill.open(to)}>{money(value)}</button>;
}

/** The two cash statements as one teal card: CASH AT STORE (opening + sale - deposit +/- expense = closing) and CASH WITH AGENCY (handed over - credited
 * by the bank = receivable). Every line, figure and drill link is the one the old statements carried; only the look changed. */
export function CashPositionCard({ cash }: { cash: Row }) {
  const c = cash ?? {};
  const income = Number(c["cash_expense_income"] ?? 0);
  const receivable = floorReceivable(c["cash_receivable_net"]);
  const closingBad = c["matches"] === false;
  const receivableBad = c["matches_receivable"] === false;
  return (
    <DashCard title="Cash Position" icon={Wallet} tone="teal" className="cashpos-card">
      <div className="cashpos-grid">
        <div className="cashpos-panel">
          <h3>
            <Store size={14} aria-hidden /> Cash at store
          </h3>
          <Line label="Opening balance" value={c["opening_balance"]} to={cashPanel("opening", "Opening balance")} />
          <Line label="Cash sale" value={c["cash_sale"]} sign="+" to={{ kind: "sale-dates", focus: "cash" }} />
          <Line label="Cash deposit" value={c["cash_deposit"]} sign="−" to={cashPanel("deposit", "Cash deposit")} />
          <Line label={income < 0 ? "Net cash expense" : "Net cash income"} value={c["cash_expense_income"]} sign={income < 0 ? "−" : "+"} to={cashPanel("expense", "Expense / income")} />
          <div className={`cashpos-bar cashpos-bar-green ${closingBad ? "stmt-bad" : ""}`}>
            <span>Closing Balance at Store</span>
            <ResultAmount value={c["closing_at_store"]} to={cashPanel("closing", "Closing at store")} />
          </div>
        </div>
        <div className="cashpos-panel">
          <h3>
            <Building2 size={14} aria-hidden /> Cash with agency
          </h3>
          <Line label="Cash handed over" value={c["cash_deposit"]} to={cashPanel("deposit", "Cash deposit")} />
          <Line label="Cash credited by bank" value={c["cash_received"]} sign="−" to={cashPanel("received", "Cash received")} />
          <div className={`cashpos-bar ${receivable > 0.005 ? "cashpos-bar-amber" : "cashpos-bar-neutral"} ${receivableBad ? "stmt-bad" : ""}`}>
            <span>Cash receivable</span>
            <ResultAmount value={receivable} to={cashPanel("receivable", "Cash receivable")} />
          </div>
        </div>
      </div>
      {closingBad ? (
        <div className="alert alert-danger" role="alert">
          <b>MISMATCH</b> — Closing balance at store ({money(c["closing_at_store"])}) does not equal the sum of column M for the last date ({money(c["check_closing"])}).
        </div>
      ) : null}
      {receivableBad ? (
        <div className="alert alert-danger" role="alert">
          <b>MISMATCH</b> — Cash receivable ({money(c["cash_receivable_net"])}) does not agree with the store-day aggregate's own deposit − credit ({money(c["check_receivable"])}).
        </div>
      ) : null}
    </DashCard>
  );
}
