import { Link } from "@tanstack/react-router";
import { FileText } from "lucide-react";
import { DataTable } from "../DataTable";
import { SummaryTables } from "./SummaryTables";
import { money, type Summary, type Row, type MatrixColumn } from "../../lib/api";
import { label } from "../table-utils";
import { useUnit } from "../../lib/unit";
import { useDrill, type Level } from "../Drill";
import { DashCard } from "./DashCard";
import { ExceptionStrip } from "./ExceptionStrip";
import { StoreTasksCard } from "./StoreTasksCard";

const MATRIX_COLUMNS = ["total_sale", "upi", "card", "total_digital", "total_cash"] as const;

export function SummaryView({ data }: { data: Summary }) {
  const m = data.matrix;
  const unit = useUnit();
  const drill = useDrill();
  // what a click on a cell opens (a cell with nothing behind it - a nil receivable - is not a link)
  const panel = (name: string, query: Record<string, string> = {}, crumb?: string): Level => ({ kind: "panel", panel: name, query, crumb });
  const DRILL: Record<string, Record<string, Level>> = {
    sale: {
      total_sale: { kind: "sale-dates", focus: "total" },
      total_cash: { kind: "sale-dates", focus: "cash" },
      upi: { kind: "mdr", mode: "upi" },
      card: { kind: "mdr", mode: "card" },
      total_digital: { kind: "mdr", mode: "digital" },
    },
    collected: {
      total_sale: panel("collected", { mode: "total" }, "Total collected"),
      total_cash: { kind: "sale-dates", focus: "cash" },
      upi: panel("collected", { mode: "upi" }, "UPI collected"),
      card: panel("collected", { mode: "card" }, "Card collected"),
      total_digital: panel("collected", { mode: "digital" }, "Digital collected"),
    },
    receivable: {
      total_sale: panel("open-bills", {}, "Open bills"),
      upi: panel("open-bills", {}, "Open bills"),
      total_digital: panel("open-bills", {}, "Open bills"),
    },
  };
  // CLAUDE.md 6.9b: matched by the SYSTEM, matched by a PERSON and asserted-but-unverified are three different figures, never one blended rate.
  return (
    <>
      <ExceptionStrip />
      <div className="summary-grid">
        <DashCard
          title="Particulars Reconciliation"
          icon={FileText}
          pill={unit === "crore" ? "All Amounts in Rs Cr" : "All Amounts in ₹ · exact"}
        >
          <div className="table-scroll">
            <table className="matrix">
              <thead>
                <tr>
                  <th>Particulars</th>
                  {MATRIX_COLUMNS.map((k) => (
                    <th key={k}>{label(k)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {["sale", "collected", "receivable"].map((field) => (
                  <tr key={field} className={field === "receivable" ? "matrix-receivable" : undefined}>
                    <td className="sticky-cell">{label(field)}</td>
                    {MATRIX_COLUMNS.map((k) => {
                      const col = m[k] as MatrixColumn;
                      const value = col?.[field as keyof MatrixColumn];
                      return (
                        <td className={`numeric ${field === "receivable" && value ? "attention-cell" : ""}`} key={k}>
                          {DRILL[field]?.[k] && Number(value) !== 0 ? (
                            <button type="button" className="amount-link" title="Click to see what is behind this amount" onClick={() => drill.open(DRILL[field][k])}>
                              {money(value)}
                            </button>
                          ) : (
                            money(value)
                          )}
                          {field === "sale" && k !== "total_sale" && typeof col?.pct === "number" ? (
                            <small className="matrix-pct">{col.pct.toFixed(1)}%</small>
                          ) : null}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </DashCard>
        <StoreTasksCard />
      </div>
      <SummaryTables data={data} />
      <section className="section">
        <div className="section-heading">
          <div>
            <h2>Store exposure</h2>
            <p>Selected period · exact values</p>
          </div>
          <Link to="/cash">Open Cash Position →</Link>
        </div>
        <DataTable
          rows={(data as Summary & { stores?: Row[] }).stores ?? []}
          columns={[
            "store",
            "total_sale",
            "digital_sale",
            "digital_received",
            "digital_receivable",
            "cash_receivable",
            "closing_balance",
          ]}
          caption="stores"
        />
      </section>
    </>
  );
}
