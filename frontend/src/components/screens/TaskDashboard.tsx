import { useMemo, type ComponentType } from "react";
import { useQuery } from "@tanstack/react-query";
import { Clock, Eye, Inbox, ListChecks, MessageSquare } from "lucide-react";
import { apiQuery, money } from "../../lib/api";
import { taskStoresPath } from "../../lib/paths";
import type { Aging, StoreRow } from "../../lib/storeWise";
import { useWorkspace } from "../Workspace";
import { StoreWiseSummary } from "./StoreWiseTable";

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
const pct = (part: number, whole: number) => (whole > 0 ? (part / whole) * 100 : 0);

type Icon = ComponentType<{ size?: number; "aria-hidden"?: boolean }>;
type StoreWise = { groups: { type: string; label: string }[]; rows: StoreRow[]; total: [number, number][]; aging_buckets?: string[]; aging_total?: Aging };

// The three LIVE statuses (CLAUDE.md 6.18): every live task is in exactly one. Closed tasks stay in the register under Status = Closed.
const STATUS: { key: string; label: string; icon: Icon; tone: string }[] = [
  { key: "open", label: "Open", icon: Inbox, tone: "blue" },
  { key: "pending", label: "Pending", icon: MessageSquare, tone: "orange" },
  { key: "wip", label: "Under Review", icon: Eye, tone: "green" },
];
const GROUP_NAMES: Record<string, string> = { open_bill: "EDC other", high_float: "High float", cms_not_done: "CMS not deposited" };
const GROUP_TONES = ["blue", "orange", "green"];
const AGE_TONES = ["fresh", "aging", "old"];

/** One horizontal bar row: label, a bar as wide as `share` of the card, and the figures. */
function BarRow({ label, share, tone, main, sub }: { label: string; share: number; tone: string; main: string; sub?: string }) {
  return (
    <div className="td-row">
      <span className="td-row-label" title={label}>{label}</span>
      <span className="td-track"><i className={`td-fill td-${tone}`} style={{ width: `${Math.max(share > 0 ? 2 : 0, Math.round(share))}%` }} /></span>
      <span className="td-row-fig"><b>{main}</b>{sub ? <small>{sub}</small> : null}</span>
    </div>
  );
}

/** The Store Task dashboard (2026-12-09): KPI cards for the live tasks, three small charts (by type, age, top stores) and the store-wise table.
 * Every figure is the API's own (the status counts from the Store Task summary, the rest from the store-wise summary the table also reads). */
export function TaskDashboard({ summary }: { summary: Record<string, unknown> | undefined }) {
  const { filter } = useWorkspace();
  const { data } = useQuery(apiQuery<StoreWise>(taskStoresPath(filter)));
  const tuple = (key: string): [number, number] => {
    const v = summary?.[key];
    return Array.isArray(v) ? [Number(v[0] ?? 0), Number(v[1] ?? 0)] : [0, 0];
  };
  const all = STATUS.reduce((sum, k) => sum + tuple(k.key)[0], 0);
  const allValue = STATUS.reduce((sum, k) => sum + tuple(k.key)[1], 0);

  const types = useMemo(() => (data?.groups ?? []).map((g, i) => ({ name: GROUP_NAMES[g.type] ?? g.label, n: data?.total[i]?.[0] ?? 0, v: data?.total[i]?.[1] ?? 0 })), [data]);
  const typeMax = Math.max(1, ...types.map((t) => t.v));
  const top = useMemo(() => {
    const rows = (data?.rows ?? []).map((r) => ({ store: r.store, n: r.cells.reduce((s, c) => s + c[0], 0), v: r.cells.reduce((s, c) => s + c[1], 0) }));
    return rows.sort((a, b) => b.v - a.v || a.store.localeCompare(b.store)).slice(0, 6);
  }, [data]);
  const topMax = Math.max(1, ...top.map((t) => t.v));
  const aging = data?.aging_total;
  const labels = data?.aging_buckets ?? [];
  const agingSum = aging ? aging.buckets.reduce((a, b) => a + b, 0) : 0;

  return (
    <div className="task-dash">
      <div className="td-kpis">
        <div className="td-kpi td-kpi-main">
          <span className="td-kpi-label"><ListChecks size={16} aria-hidden />Live tasks</span>
          <strong>{n0(all)}</strong>
          <small>{money(allValue)} · {data ? n0(data.rows.length) : "–"} stores</small>
        </div>
        {STATUS.map(({ key, label, icon: Icon, tone }) => {
          const [count, value] = tuple(key);
          return (
            <div className={`td-kpi td-kpi-${tone}`} key={key}>
              <span className="td-kpi-label"><Icon size={16} aria-hidden />{label}</span>
              <strong>{n0(count)}</strong>
              <small>{money(value)} · {pct(count, all).toFixed(1)}%</small>
              <span className="td-kpi-bar"><i style={{ width: `${Math.round(pct(count, all))}%` }} /></span>
            </div>
          );
        })}
        <div className="td-kpi td-kpi-red">
          <span className="td-kpi-label"><Clock size={16} aria-hidden />Oldest task</span>
          <strong>{aging ? `${n0(aging.oldest)} d` : "–"}</strong>
          <small>{aging ? `${n0(aging.buckets[2] ?? 0)} older than 30 days` : " "}</small>
        </div>
      </div>

      <div className="td-charts">
        <section className="td-card">
          <h3>Live tasks by type</h3>
          {!types.length ? <p className="muted">–</p> : types.map((t, i) => <BarRow key={t.name} label={t.name} share={(t.v / typeMax) * 100} tone={GROUP_TONES[i % 3]} main={money(t.v)} sub={`${n0(t.n)} tasks`} />)}
        </section>
        <section className="td-card">
          <h3>Age of live tasks</h3>
          {!aging || !agingSum ? <p className="muted">–</p> : (
            <>
              <div className="td-stack" role="img" aria-label={labels.map((l, i) => `${aging.buckets[i]} in ${l}`).join(", ")}>
                {aging.buckets.map((n, i) => (n ? <i key={i} className={`td-age-${AGE_TONES[i % 3]}`} style={{ flex: n }} title={`${labels[i]}: ${n0(n)}`} /> : null))}
              </div>
              <div className="td-legend">
                {aging.buckets.map((n, i) => (
                  <span key={i}><i className={`td-age-${AGE_TONES[i % 3]}`} />{labels[i]}<b>{n0(n)}</b><small>{pct(n, agingSum).toFixed(0)}%</small></span>
                ))}
              </div>
            </>
          )}
        </section>
        <section className="td-card">
          <h3>Top stores by value</h3>
          {!top.length ? <p className="muted">–</p> : top.map((t) => <BarRow key={t.store} label={t.store} share={(t.v / topMax) * 100} tone="blue" main={money(t.v)} sub={`${n0(t.n)} tasks`} />)}
        </section>
      </div>

      <StoreWiseSummary />
    </div>
  );
}
