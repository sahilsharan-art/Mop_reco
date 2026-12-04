import { Fragment } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiQuery } from "../../lib/api";
import { taskStoresPath, taskTypesPath } from "../../lib/paths";
import { useWorkspace } from "../Workspace";
import { useDrill } from "../Drill";
import { Skeleton } from "../ui";

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
const rupees = (v: unknown) => `₹${Number(v ?? 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const plain = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const pct = (part: number, whole: number) => (whole > 0 ? (part / whole) * 100 : 0);

type TypeRow = { type: string; label: string; stores: number; tasks: number; amount: number };

// The four statuses (CLAUDE.md 6.18): every task is in exactly one, so open + pending + under review + closed is the whole filtered population.
const KPIS: { key: string; label: string; hint: string; tone: "live" | "done" }[] = [
  { key: "open", label: "Open", hint: "Raised, no store reply yet", tone: "live" },
  { key: "pending", label: "Pending", hint: "Store replied, awaiting review", tone: "live" },
  { key: "wip", label: "Under review", hint: "Head office is acting on it", tone: "live" },
  { key: "closed", label: "Closed", hint: "Resolved by the data or a person", tone: "done" },
];

/** The Store Task dashboard (2026-12-03): the four status tiles, each with its share of all tasks, and the live tasks by type. Follows the
 * sidebar's dates, region / cluster and store. A cross-type value total is never shown (bill value, float and deposit are different things). */
export function TaskDashboard({ summary }: { summary: Record<string, unknown> | undefined }) {
  const { filter } = useWorkspace();
  const drill = useDrill();
  const { data } = useQuery(apiQuery<{ rows: TypeRow[] }>(taskTypesPath(filter)));
  const tuple = (key: string): [number, number] => {
    const v = summary?.[key];
    return Array.isArray(v) ? [Number(v[0] ?? 0), Number(v[1] ?? 0)] : [0, 0];
  };
  const all = KPIS.reduce((sum, k) => sum + tuple(k.key)[0], 0);
  const live = (data?.rows ?? []).reduce((sum, r) => sum + r.tasks, 0);
  return (
    <div className="task-dash">
      <div className="task-kpis">
        {KPIS.map((k) => {
          const [count, value] = tuple(k.key);
          const share = pct(count, all);
          return (
            <div className={`task-kpi task-kpi-${k.tone}`} key={k.key}>
              <span className="task-kpi-label">{k.label}</span>
              {count && k.tone === "live" ? (
                <button
                  type="button"
                  className="task-kpi-count amount-link"
                  title="Click to see these tasks"
                  onClick={() => drill.open({ kind: "panel", panel: "tasks", query: {}, crumb: "Store tasks" })}
                >
                  {n0(count)}
                </button>
              ) : (
                <strong className="task-kpi-count">{n0(count)}</strong>
              )}
              <span className="task-kpi-value">{rupees(value)}</span>
              <div className="task-kpi-bar" role="img" aria-label={`${share.toFixed(1)}% of all tasks`}>
                <i style={{ width: `${Math.max(share, count ? 1.5 : 0)}%` }} />
              </div>
              <small>
                {share.toFixed(1)}% of all tasks · {k.hint}
              </small>
            </div>
          );
        })}
      </div>
      <section className="task-type-card">
        <header>
          <h3>Live tasks by type</h3>
          <span>{data ? `${n0(live)} live tasks` : ""}</span>
        </header>
        {!data ? (
          <Skeleton rows={5} height={18} label="Reading the store tasks" />
        ) : (
          <table className="task-type-table">
            <thead>
              <tr>
                <th>Type</th>
                <th className="numeric">Live tasks</th>
                <th aria-label="Share of live tasks" />
                <th className="numeric">Value</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => {
                const share = pct(r.tasks, live);
                return (
                  <tr key={r.type}>
                    <td>{r.label}</td>
                    <td className="numeric">{n0(r.tasks)}</td>
                    <td className="task-type-share">
                      <div className="task-kpi-bar" role="img" aria-label={`${share.toFixed(1)}% of live tasks`}>
                        <i style={{ width: `${Math.max(share, r.tasks ? 1.5 : 0)}%` }} />
                      </div>
                      <small>{share.toFixed(1)}%</small>
                    </td>
                    <td className="numeric">{plain(r.amount)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>
      <StoreWiseSummary />
    </div>
  );
}

type StoreWise = {
  groups: { type: string; label: string }[];
  rows: { store: string; cells: [number, number][] }[];
  total: [number, number][];
};
// whole rupees with Indian grouping, whatever the Rs / Cr switch says (a store's task volume is a few thousand rupees)
const whole = (v: unknown) => Math.round(Number(v ?? 0)).toLocaleString("en-IN");

/** The store-wise summary: one row per store, three groups of (open tickets, volume), LIVE tasks only, with a Total row - the layout of the
 * downloaded store-task summary sheet. Follows the sidebar's dates, region / cluster and store. */
function StoreWiseSummary() {
  const { filter } = useWorkspace();
  const { data } = useQuery(apiQuery<StoreWise>(taskStoresPath(filter)));
  return (
    <section className="task-type-card">
      <header>
        <h3>Store-wise summary</h3>
        <span>{data ? `${n0(data.rows.length)} stores with live tasks` : ""}</span>
      </header>
      {!data ? (
        <Skeleton rows={8} height={18} label="Reading the stores" />
      ) : !data.rows.length ? (
        <p className="muted">No live tasks for this selection.</p>
      ) : (
        <div className="task-store-scroll task-wide-scroll">
          <table className="task-store-table task-wide-table">
            <thead>
              <tr>
                <th rowSpan={2} className="task-store-left">Store code</th>
                {data.groups.map((g) => (
                  <th key={g.type} colSpan={2}>{g.label}</th>
                ))}
              </tr>
              <tr>
                {data.groups.map((g) => (
                  <Fragment key={g.type}>
                    <th>open ticket</th>
                    <th>Volume</th>
                  </Fragment>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => (
                <tr key={r.store}>
                  <td className="task-store-left">{r.store}</td>
                  {r.cells.map(([n, v], i) => (
                    <Fragment key={i}>
                      <td className="numeric">{n0(n)}</td>
                      <td className="numeric">{whole(v)}</td>
                    </Fragment>
                  ))}
                </tr>
              ))}
              <tr className="task-store-total">
                <td className="task-store-left">Total</td>
                {data.total.map(([n, v], i) => (
                  <Fragment key={i}>
                    <td className="numeric">{n0(n)}</td>
                    <td className="numeric">{whole(v)}</td>
                  </Fragment>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
