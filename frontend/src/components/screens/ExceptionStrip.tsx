import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Coins, FileWarning, MoreHorizontal } from "lucide-react";
import { apiQuery } from "../../lib/api";
import { exceptionStripPath } from "../../lib/paths";
import { useWorkspace } from "../Workspace";
import { Skeleton } from "../ui";

type Strip = {
  cash_short_excess: { stores: number; net_shortage: number; threshold: number };
  bills_pending: { stores: number; lines: number; amount: number };
  others: { stores: number; tasks: number; label: string };
  open_exceptions: number;
};

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
const stores = (n: number) => `${n0(n)} ${Number(n) === 1 ? "Store" : "Stores"}`;
const rupees = (v: unknown) => `₹${Number(v ?? 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;

/** The exceptions strip: three SEPARATE store counts - never added into one figure (CLAUDE.md 6.9a: money not received and money received
 * but not billed point in opposite directions). Follows the sidebar's dates, region / cluster and store. */
export function ExceptionStrip() {
  const { filter } = useWorkspace();
  const { data, isError } = useQuery(apiQuery<Strip>(exceptionStripPath(filter)));
  return (
    <section className="exception-strip" aria-label="Exceptions">
      <div className="exception-strip-title">
        <AlertTriangle size={28} aria-hidden />
        <strong>Exceptions</strong>
      </div>
      {!data ? (
        isError ? (
          <p className="exception-strip-note">The exception counts could not be read.</p>
        ) : (
          <Skeleton rows={1} height={34} className="exception-strip-skeleton" label="Reading the exceptions" />
        )
      ) : (
        <>
          <div className="exception-strip-item" title={`Stores whose net cashier short/excess shortage is above ${rupees(data.cash_short_excess.threshold)} (net ${rupees(data.cash_short_excess.net_shortage)})`}>
            <Coins size={26} aria-hidden />
            <span>
              <b>Cash Shortage / Excess</b>
              <em>{stores(data.cash_short_excess.stores)}</em>
            </span>
          </div>
          <div className="exception-strip-item" title={`${n0(data.bills_pending.lines)} bill lines, ${rupees(data.bills_pending.amount)} not received`}>
            <FileWarning size={26} aria-hidden />
            <span>
              <b>Bill Reconciliation Pending</b>
              <em>{stores(data.bills_pending.stores)}</em>
            </span>
          </div>
          <div className="exception-strip-item" title={`${n0(data.others.tasks)} live tasks: ${data.others.label}`}>
            <MoreHorizontal size={26} aria-hidden />
            <span>
              <b>Others</b>
              <em>{stores(data.others.stores)}</em>
            </span>
          </div>
        </>
      )}
      <Link to="/exceptions" className="exception-strip-button">
        View Details <ArrowRight size={16} aria-hidden />
      </Link>
    </section>
  );
}
