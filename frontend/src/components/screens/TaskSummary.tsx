import { Fragment } from "react";
import { useQuery } from "@tanstack/react-query";
import { Minus, Plus } from "lucide-react";
import { apiQuery, params } from "../../lib/api";
import { taskTypesPath } from "../../lib/paths";
import { useWorkspace } from "../Workspace";
import { useUiSet } from "../../lib/uiState";
import { Button, Skeleton } from "../ui";

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
// Whole rupees with Indian grouping, whatever the Rs / Cr switch says: a store's task volume is a few thousand rupees, and "Rs 0.02 Cr" hides it.
const rs = (v: unknown) => Math.round(Number(v ?? 0)).toLocaleString("en-IN");

type TypeRow = { type: string; label: string; stores: number; tasks: number; value: number | null };
type StoreRows = {
  label: string;
  group: string;
  rows: { store: string; tickets: number; volume: number }[];
  total_tickets: number;
  total_volume: number;
};

/** Live store tasks by type (CLAUDE.md 6.17, shown on the Summary 2026-12-03): the Store Task engines' own counts, one row per type, each
 * opening onto its stores (open tickets and volume, biggest first). Follows the sidebar's dates, region / cluster and store. A float has no
 * single value to total, so its parent row shows a dash. */
export function TaskSummary() {
  const { filter } = useWorkspace();
  const { data } = useQuery(apiQuery<{ rows: TypeRow[] }>(taskTypesPath(filter)));
  // the task types a person opened are remembered across visits and a refresh; a remembered type that is not in the data renders nothing
  const [openTypes, typeSet] = useUiSet("tasks.openTypes");
  if (!data) return <Skeleton rows={6} height={18} label="Reading the store tasks" />;
  return (
    <section className="section">
      <div className="section-heading">
        <div>
          <h2>Store tasks</h2>
        </div>
      </div>
      <table className="strip task-summary">
        <thead>
          <tr>
            <th />
            <th>Type</th>
            <th>Stores</th>
            <th>Live tasks</th>
            <th>Value</th>
          </tr>
        </thead>
        <tbody>
          {data.rows.map((r) => {
            const isOpen = openTypes.has(r.type);
            return (
              <Fragment key={r.type}>
                <tr>
                  <td className="task-summary-toggle">
                    <Button
                      variant="icon"
                      aria-label={`${isOpen ? "Hide" : "Show"} ${r.label} store by store`}
                      aria-expanded={isOpen}
                      onClick={() => typeSet.toggle(r.type)}
                    >
                      {isOpen ? <Minus size={14} /> : <Plus size={14} />}
                    </Button>
                  </td>
                  <td>{r.label}</td>
                  <td className="numeric">{n0(r.stores)}</td>
                  <td className="numeric">{n0(r.tasks)}</td>
                  <td className="numeric">{r.value === null ? "-" : rs(r.value)}</td>
                </tr>
                {isOpen ? (
                  <tr className="task-summary-stores">
                    <td />
                    <td colSpan={4}>
                      <StoreByStore type={r.type} />
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

function StoreByStore({ type }: { type: string }) {
  const { filter } = useWorkspace();
  const { data } = useQuery(apiQuery<StoreRows>(`/summary/task-types/${type}?${params(filter)}`));
  if (!data) return <Skeleton rows={4} height={18} label="Reading the stores" />;
  if (!data.rows.length) return <p className="muted">No live tasks of this type.</p>;
  return (
    <div className="task-store-scroll">
      <table className="task-store-table">
        <thead>
          <tr>
            <th rowSpan={2} className="task-store-left">Store code</th>
            <th colSpan={2}>{data.group}</th>
          </tr>
          <tr>
            <th>open ticket</th>
            <th>Volume</th>
          </tr>
        </thead>
        <tbody>
          {data.rows.map((r) => (
            <tr key={r.store}>
              <td className="task-store-left">{r.store}</td>
              <td className="numeric">{n0(r.tickets)}</td>
              <td className="numeric">{rs(r.volume)}</td>
            </tr>
          ))}
          <tr className="task-store-total">
            <td className="task-store-left">Total</td>
            <td className="numeric">{n0(data.total_tickets)}</td>
            <td className="numeric">{rs(data.total_volume)}</td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}
