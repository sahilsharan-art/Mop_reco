import type { ComponentType } from "react";
import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, FileText, Settings } from "lucide-react";
import { apiQuery, money } from "../../lib/api";
import { taskTypesPath } from "../../lib/paths";
import { useWorkspace } from "../Workspace";
import { SkeletonCards } from "../ui";
import { DashCard } from "./DashCard";

type TypeRow = { type: string; label: string; stores: number; tasks: number; amount: number };

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");

const TILES: { type: string; label: string; tone: "blue" | "green" | "orange"; icon: ComponentType<{ size?: number; "aria-hidden"?: boolean }> }[] = [
  { type: "open_bill", label: "Open Bill", tone: "blue", icon: FileText },
  { type: "cms_not_done", label: "CMS Not Done", tone: "green", icon: Settings },
  { type: "high_float", label: "High Float", tone: "orange", icon: AlertTriangle },
];

/** The Store Tasks card: one tinted tile per live task type. Big number = stores with live tasks of that type, then the live tasks and their
 * value (the float amount for High Float). Types are never summed into one figure. Follows the sidebar's filter. */
export function StoreTasksCard() {
  const { filter } = useWorkspace();
  const { data, isError } = useQuery(apiQuery<{ rows: TypeRow[] }>(taskTypesPath(filter)));
  const byType = new Map((data?.rows ?? []).map((r) => [r.type, r]));
  return (
    <DashCard
      title="Store Tasks"
      icon={FileText}
      action={
        <Link to="/tasks" className="dash-card2-link">
          View All <ArrowRight size={16} aria-hidden />
        </Link>
      }
    >
      {!data ? (
        isError ? (
          <p className="muted">The store tasks could not be read.</p>
        ) : (
          <SkeletonCards count={3} label="Reading the store tasks" />
        )
      ) : (
        <div className="task-tiles">
          {TILES.map(({ type, label, tone, icon: Icon }) => {
            const r = byType.get(type);
            return (
              <div className={`task-tile task-tile-${tone}`} key={type}>
                <div className="task-tile-head">
                  <span className="task-tile-label">
                    <Icon size={18} aria-hidden />
                    {label}
                  </span>
                  <Link to="/tasks" className="task-tile-view" aria-label={`View ${label} tasks`} title={`View ${label} tasks`}>
                    <ArrowRight size={14} aria-hidden />
                  </Link>
                </div>
                <div className="task-tile-main">
                  <strong className="task-tile-count">{n0(r?.stores)}</strong>
                  <small className="task-tile-sub">{Number(r?.stores) === 1 ? "Store" : "Stores"}</small>
                </div>
                <div className="task-tile-stat">
                  <b className="task-tile-tasks">{n0(r?.tasks)}</b>
                  <small className="task-tile-sub">Live Tasks</small>
                </div>
                <div className="task-tile-stat">
                  <b className="task-tile-value">{money(r?.amount ?? 0)}</b>
                  <small className="task-tile-sub">Value</small>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </DashCard>
  );
}
