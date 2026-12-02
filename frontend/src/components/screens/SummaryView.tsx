import { Link } from "@tanstack/react-router";
import { DataTable } from "../DataTable";
import { SummaryTables } from "./SummaryTables";
import type React from "react";
import { useState, useMemo } from "react";
import { useSuspenseQuery, useQueryClient } from "@tanstack/react-query";
import {
  Search,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Download,
  MoreHorizontal,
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
  money,
  api,
  download,
  type TableData,
  type Summary,
  type Row,
  type MatrixColumn,
} from "../../lib/api";
import { useWorkspace } from "../Workspace";
import { Button, Modal, Pill } from "../ui";
import { label, type ScreenKind } from "../table-utils";
import { currentUnit } from "../../lib/unit";
import { useDrill, type Level } from "../Drill";
export function SummaryView({ data }: { data: Summary }) {
  const m = data.matrix;
  const total = m["total_sale"] as MatrixColumn;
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
      <section className="section">
        <div className="section-heading">
          <div>
            <h2>Particulars</h2>
            <p>Sale, collected and receivable</p>
          </div>
          <Pill>{currentUnit() === "crore" ? "Rs Cr · rounded" : "₹ · Exact values"}</Pill>
        </div>
        <div className="table-scroll">
          <table className="matrix">
            <thead>
              <tr>
                <th>Particulars</th>
                {[
                  "total_sale",
                  "upi",
                  "card",
                  "total_digital",
                  "total_cash",
                ].map((k) => (
                  <th key={k}>{label(k)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {["sale", "collected", "receivable"].map((field) => (
                <tr key={field}>
                  <td className="sticky-cell">{label(field)}</td>
                  {[
                    "total_sale",
                    "upi",
                    "card",
                    "total_digital",
                    "total_cash",
                  ].map((k) => {
                    const col = m[k] as MatrixColumn;
                    const value = col?.[field as keyof MatrixColumn];
                    return (
                      <td
                        className={`numeric ${field === "receivable" && value ? "attention-cell" : ""}`}
                        key={k}
                      >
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
      </section>
      <DashPanels data={data} total={total} />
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
function Metric({
  icon: Icon,
  title,
  value,
  detail,
  tone = "primary",
}: {
  icon: typeof Wallet;
  title: string;
  value: string;
  detail: string;
  tone?: string;
}) {
  return (
    <div className={`metric metric-${tone}`}>
      <span>
        {title}
        <Icon size={16} />
      </span>
      <strong>{value}</strong>
      <small>{detail}</small>
    </div>
  );
}

function DashPanels({
  data,
  total,
}: {
  data: Summary;
  total: MatrixColumn | undefined;
}) {
  const m = data.matrix;
  const r = data.risk ?? {};
  const sale = Number(total?.sale ?? 0),
    col = Number(total?.collected ?? 0),
    rec = Number(total?.receivable ?? 0);
  const coll = sale ? Math.min(100, (col / sale) * 100) : 0;
  const mix = [
    ["UPI", "upi", "mix-a"],
    ["Card", "card", "mix-b"],
    ["Cash", "total_cash", "mix-c"],
  ].map(([l, k, c]) => ({
    l,
    c,
    v: Number((m[k] as MatrixColumn)?.sale ?? 0),
  }));
  const mixT = mix.reduce((a, b) => a + b.v, 0) || 1;
  const risk = [
    {
      l: "Not received",
      d: "Bill exists, money missing",
      n: r["not_received_count"],
      v: Number(r["not_received_value"] ?? 0),
      t: "danger",
    },
    {
      l: "Received, not billed",
      d: "Money arrived without a bill",
      n: r["received_not_billed_count"],
      v: Number(r["received_not_billed_value"] ?? 0),
      t: "warning",
    },
    {
      l: "Other exceptions",
      d: "Duplicates, store mapping, files",
      n: r["other_count"],
      v: Number(r["other_value"] ?? 0),
      t: "neutral",
    },
  ];
  const riskT = risk.reduce((a, b) => a + Math.abs(b.v), 0) || 1;
  const top = data.exceptions[0];
  return (
    <>
      <div className="dash-grid">
        <section className="dash-card">
          <div className="section-heading">
            <div>
              <h2>Collection health</h2>
              <p>Collected vs total sale</p>
            </div>
          </div>
          <div className="ring-wrap">
            <div
              className="ring"
              style={{ "--pct": `${coll}%` } as React.CSSProperties}
            >
              <strong>{coll.toFixed(1)}%</strong>
              <small>collected</small>
            </div>
            <dl className="ring-legend">
              <div>
                <dt>Sale</dt>
                <dd>{money(sale)}</dd>
              </div>
              <div>
                <dt>Collected</dt>
                <dd className="ok">{money(col)}</dd>
              </div>
              <div>
                <dt>Receivable</dt>
                <dd className="bad">{money(rec)}</dd>
              </div>
            </dl>
          </div>
        </section>
        <section className="dash-card">
          <div className="section-heading">
            <div>
              <h2>Risk distribution</h2>
              <p>Opposite risks kept separate</p>
            </div>
          </div>
          <div className="risk-bar">
            {risk.map((x) => (
              <span
                key={x.l}
                className={`rb-${x.t}`}
                style={{ width: `${(Math.abs(x.v) / riskT) * 100}%` }}
              />
            ))}
          </div>
          {risk.map((x) => (
            <div key={x.l} className={`risk-row rr-${x.t}`}>
              <div>
                <strong>{x.l}</strong>
                <small>{x.d}</small>
              </div>
              <span className="pill">{String(x.n ?? 0)}</span>
              <b>{money(x.v)}</b>
            </div>
          ))}
        </section>
        <section className="dash-card">
          <div className="section-heading">
            <div>
              <h2>Payment mix</h2>
              <p>Share of sale by mode</p>
            </div>
          </div>
          <div className="mix-bar">
            {mix.map((x) => (
              <span
                key={x.l}
                className={x.c}
                style={{ width: `${(x.v / mixT) * 100}%` }}
              />
            ))}
          </div>
          {mix.map((x) => (
            <div key={x.l} className="mix-row">
              <i className={x.c} />
              <span>{x.l}</span>
              <em>{((x.v / mixT) * 100).toFixed(1)}%</em>
              <b>{money(x.v)}</b>
            </div>
          ))}
        </section>
      </div>
    </>
  );
}
