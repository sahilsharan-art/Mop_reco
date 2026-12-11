import { createContext, useContext, useEffect, useMemo, useState } from "react";
import {
  Link,
  Outlet,
  useRouterState,
  useNavigate,
  useRouter,
} from "@tanstack/react-router";
import { useSuspenseQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  LayoutDashboard,
  ListChecks,
  Wallet,
  Landmark,
  TriangleAlert,
  Upload,
  Database,
  Users,
  LogOut,
  RefreshCw,
  CalendarDays,
  Layers,
  MapPin,
  Store,
  ArrowUpRight,
  Link2,
  RotateCcw,
  GitCompareArrows,
  Play,
  KeyRound,
  ShoppingCart,
} from "lucide-react";
import { bootstrapQuery, noticesQuery, api, apiQuery, type Filter, type Bootstrap, type Notice } from "../lib/api";
import { exceptionStripPath } from "../lib/paths";
import { formatBadge } from "../lib/summaryCards";
import { PasswordDialog } from "./screens/PasswordDialog";
import { setUnit, useUnit } from "../lib/unit";
import { useDataVersionWatcher } from "../lib/dataVersion";
import { clearPersistedCache } from "../lib/queryPersist";
import { clearUiState, useScrollMemory, useUiState } from "../lib/uiState";
import { uiStore } from "../lib/uiStateStore";
import { monthOptions, monthRange, selectedMonth } from "../lib/monthFilter";
import { expandFilter, hydrateFilter, sameFilter, toStored, type StoredFilter } from "../lib/workspaceFilter";
import { prefetchScreen, resumePrefetch, scheduleIdlePrefetch, screenKeyForPath, suspendPrefetch } from "../lib/prefetch";
import { DrillProvider } from "./Drill";
import { Button, Pill } from "./ui";
import { toast } from "sonner";
/** Real regions and clusters first, then Closed, then Unassigned (the dashboard's order). */
const rank = (x: string) => (x === "Unassigned" ? 2 : x === "Closed" ? 1 : 0);
const order = (a: string, b: string) => rank(a) - rank(b) || a.localeCompare(b, undefined, { numeric: true });
const nav = [
  { to: "/summary", label: "Summary", icon: LayoutDashboard },
  { to: "/tasks", label: "Store Task", icon: ListChecks },
  { to: "/cash", label: "Cash Position", icon: Wallet },
  { to: "/float", label: "Float", icon: Landmark },
  { to: "/cms", label: "CMS Review", icon: GitCompareArrows },
  { to: "/exceptions", label: "Exceptions", icon: TriangleAlert },
  { to: "/uploads", label: "Upload", icon: Upload },
  { to: "/masters", label: "Masters", icon: Database },
  { to: "/matching", label: "Matching", icon: Link2 },
  { to: "/refunds", label: "Refunds", icon: RotateCcw },
  { to: "/runs", label: "Runs", icon: Play },
  { to: "/users", label: "Users", icon: Users },
] as const;
const Context = createContext<{ filter: Filter; bootstrap: Bootstrap } | null>(
  null,
);
export function useWorkspace() {
  const x = useContext(Context);
  if (!x) throw new Error("Workspace context unavailable");
  return x;
}
/** The warnings the old dashboard showed on every page: a cut-off POS file, parked Axis, a period the run does not cover, a failed control,
 * a bills / transactions MISMATCH. Loud when something is wrong; nothing at all when everything holds. Loaded beside the screen, never blocking it. */
function Notices({ filter, latestRun }: { filter: Filter; latestRun: number | null }) {
  const { data, isError } = useQuery(noticesQuery(filter));
  const items: Notice[] = [...(data?.notices ?? [])];
  if (latestRun && filter.run_id && Number(filter.run_id) !== latestRun)
    items.unshift({
      key: "not_latest_run",
      level: "warning",
      title: `Run #${filter.run_id} is not the latest completed run`,
      text: `The latest completed run is #${latestRun}. These figures are as of the older run, and changes cannot be saved against it.`,
    });
  if (isError)
    items.push({
      key: "notices_failed",
      level: "info",
      title: "Warnings could not be loaded",
      text: "Do not assume the data is complete. Refresh the page; if this stays, tell your administrator.",
    });
  if (!items.length) return null;
  return (
    <div className="notices">
      {items.map((n) => (
        <div key={n.key} className={`notice notice-${n.level}`} role={n.level === "error" ? "alert" : "status"}>
          <strong>{n.title}</strong>
          <span>{n.text}</span>
        </div>
      ))}
    </div>
  );
}
export function Workspace() {
  const { data: bootstrap } = useSuspenseQuery(bootstrapQuery);
  const defaults = useMemo<Filter>(
    () => ({
      run_id: String(bootstrap.run_id ?? ""),
      date_from: bootstrap.date_from,
      date_to: bootstrap.date_to,
      store: "",
      region: "",
      cluster: "",
    }),
    [bootstrap.run_id, bootstrap.date_from, bootstrap.date_to],
  );
  // The applied filter is remembered across screens and a refresh (sign-out clears it). Only what the person chose is saved: no run, and "" for a date
  // that is the run's default (lib/workspaceFilter.ts), so a refreshed tab opens on the latest run and its whole range. Checked against the server once, at open.
  useState(() => hydrateFilter(uiStore, "workspace.filter", bootstrap, defaults));
  const [stored, setStored] = useUiState<StoredFilter | null>("workspace.filter", null);
  const filter = useMemo(() => expandFilter(stored, defaults), [stored, defaults]);
  const setFilter = (f: Filter) => setStored(toStored(f, defaults));
  // what is being edited in the sidebar before it is applied (not remembered: it follows the applied filter whenever nothing is being edited)
  const [edit, setDraft] = useState<Filter | null>(null);
  const draft = edit ?? filter;
  // no Apply button: a change to any filter refreshes the screens. Dates apply once both are set and in order (or both are empty = the run's whole range).
  useEffect(() => {
    if (!edit) return;
    // nothing to apply: the same selection (the run does not count, "" dates are the defaults). The override is dropped only when no date input is blank,
    // so a field the person has just cleared is not refilled under them.
    if (sameFilter(edit, filter, defaults)) {
      if (edit.date_from && edit.date_to) setDraft(null);
      return;
    }
    const datesOk = (!edit.date_from && !edit.date_to) || (!!edit.date_from && !!edit.date_to && edit.date_from <= edit.date_to);
    if (!datesOk) return;
    const timer = setTimeout(() => {
      setFilter(edit);
      setDraft(null); // applied: the inputs follow the applied filter again (a stale override must never be re-applied later)
    }, 250);
    return () => clearTimeout(timer);
  }, [edit, filter]); // eslint-disable-line react-hooks/exhaustive-deps
  const [password, setPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const unit = useUnit();
  const hier = bootstrap.hierarchy;
  const rows = hier?.stores ?? [];
  const regions = [...new Set(rows.map((r) => r.region))].sort(order);
  const clusters = [...new Set(rows.filter((r) => !draft.region || r.region === draft.region).map((r) => r.cluster))].sort(order);
  const storeList = rows
    .filter((r) => (!draft.region || r.region === draft.region) && (!draft.cluster || r.cluster === draft.cluster))
    .map((r) => r.store);
  const storeChoices = hier?.has_any ? storeList : bootstrap.stores;
  const qc = useQueryClient();
  useDataVersionWatcher();
  const navigate = useNavigate();
  const path = useRouterState({ select: (s) => s.location.pathname });
  // The scroll position is restored only once the route's content has rendered: the router says so with "onRendered" (a 600 ms fallback if it never does)
  const router = useRouter();
  const [renderedPath, setRenderedPath] = useState(path);
  useEffect(() => router.subscribe("onRendered", (e) => setRenderedPath(e.toLocation.pathname)), [router]);
  useEffect(() => {
    const t = setTimeout(() => setRenderedPath(path), 600);
    return () => clearTimeout(t);
  }, [path]);
  useScrollMemory(path, renderedPath === path);
  const active = nav.find((x) => x.to === path);
  // the Exceptions tab's badge: the strip's own request (same key), so it is one cached read shared with the Summary strip and prefetched with it
  const { data: strip } = useQuery(apiQuery<{ open_exceptions?: number }>(exceptionStripPath(filter)));
  const exceptionBadge = formatBadge(strip?.open_exceptions);
  // Warm a screen's first-open queries before it is opened: all of them start together, instead of one after another as its sections mount.
  const warm = (to: string) => {
    const key = screenKeyForPath(to);
    if (key) void prefetchScreen(qc, key, filter);
  };
  // When the app has been showing a screen for a while, quietly warm the others (one at a time, idle only). A new filter or screen cancels and re-arms it.
  const currentScreen = screenKeyForPath(path);
  useEffect(() => scheduleIdlePrefetch(qc, currentScreen, filter), [qc, currentScreen, filter]);
  // a workspace that mounts is signed in: prefetching is allowed (sign-out suspends it)
  useEffect(() => {
    resumePrefetch();
  }, []);
  async function signOut() {
    setBusy(true);
    suspendPrefetch();
    // Figures are dropped first, so a failed logout request never leaves them behind on a shared PC; we only leave the workspace once the server confirms.
    clearPersistedCache();
    qc.clear();
    clearUiState();
    try {
      await api("/auth/logout", { method: "POST" });
      // a request that started after the first clear may have refilled the cache or the remembered screen state: drop it again before leaving
      clearPersistedCache();
      qc.clear();
      clearUiState();
      await navigate({ to: "/login" });
    } catch (e) {
      resumePrefetch();
      toast.error(e instanceof Error ? e.message : "Sign out failed.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Context.Provider value={{ filter, bootstrap }}>
      <div className="app">
        <header className="brand-bar">
          <span className="brand-cart" aria-hidden="true">
            <ShoppingCart size={16} strokeWidth={2} />
          </span>
          <div className="identity">
            <div className="brand-mark">CK</div>
            <div>
              <strong>MOP Reconciliation</strong>
              <span>Retail finance operations</span>
            </div>
          </div>
          <div className="account">
            <span className="account-name">{bootstrap.user.display_name}</span>
            <Pill>
              {bootstrap.user.role === "admin" ? "Administrator" : bootstrap.user.role === "viewer" ? "Viewer" : "Operator"}
            </Pill>
            <Button
              variant="icon"
              aria-label="Change password"
              title="Change password"
              onClick={() => setPassword(true)}
            >
              <KeyRound size={17} />
            </Button>
            <Button
              variant="icon"
              aria-label="Sign out"
              title="Sign out"
              busy={busy}
              onClick={signOut}
            >
              <LogOut size={17} />
            </Button>
          </div>
        </header>
        <nav className="main-nav" aria-label="Main navigation">
          {nav
            .filter((x) => (bootstrap.user.screens ? bootstrap.user.screens.includes(x.to.slice(1)) : x.to !== "/users" || bootstrap.user.role === "admin"))
            .map((x) => (
              <Link
                key={x.to}
                to={x.to}
                className={path === x.to ? "nav-link active" : "nav-link"}
                onMouseEnter={() => warm(x.to)}
                onFocus={() => warm(x.to)}
                onTouchStart={() => warm(x.to)}
                onClick={() => warm(x.to)}
              >
                <x.icon size={16} />
                {x.label}
                {x.to === "/exceptions" && exceptionBadge ? (
                  <span className="nav-badge" aria-label={`${Number(strip?.open_exceptions).toLocaleString("en-IN")} open exceptions`}>
                    {exceptionBadge}
                  </span>
                ) : null}
              </Link>
            ))}
        </nav>
        <main className="page">
          <form
            className="filter-band"
            onSubmit={(e) => e.preventDefault()}
          >
            {hier?.has_any ? (
              <>
                <label className="filter-card">
                  <span>
                    <MapPin size={13} /> Region
                  </span>
                  <select
                    aria-label="Region filter"
                    value={draft.region}
                    onChange={(e) => setDraft({ ...draft, region: e.target.value, cluster: "", store: "" })}
                  >
                    <option value="">All regions</option>
                    {regions.map((r) => (
                      <option key={r}>{r}</option>
                    ))}
                  </select>
                </label>
                <label className="filter-card">
                  <span>
                    <Layers size={13} /> Cluster
                  </span>
                  <select
                    aria-label="Cluster filter"
                    value={draft.cluster}
                    onChange={(e) => setDraft({ ...draft, cluster: e.target.value, store: "" })}
                  >
                    <option value="">All clusters</option>
                    {clusters.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                </label>
              </>
            ) : null}
            <label className="filter-card">
              <span>
                <Store size={13} /> Store
              </span>
              <select
                aria-label="Store filter"
                value={draft.store}
                onChange={(e) => setDraft({ ...draft, store: e.target.value })}
              >
                <option value="">All stores</option>
                {storeChoices.map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            </label>
            <label className="filter-card">
              <span>
                <CalendarDays size={13} /> Month
              </span>
              <select
                aria-label="Month filter"
                value={selectedMonth(draft.date_from, draft.date_to, bootstrap.date_from, bootstrap.date_to)}
                onChange={(e) => {
                  const v = e.target.value;
                  if (v === "custom") return;
                  const r = v ? monthRange(v, bootstrap.date_from, bootstrap.date_to) : { date_from: bootstrap.date_from, date_to: bootstrap.date_to };
                  if (r) setDraft({ ...draft, ...r });
                }}
              >
                <option value="">All months</option>
                {selectedMonth(draft.date_from, draft.date_to, bootstrap.date_from, bootstrap.date_to) === "custom" ? (
                  <option value="custom" disabled>
                    Custom dates
                  </option>
                ) : null}
                {monthOptions(bootstrap.date_from, bootstrap.date_to).map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="filter-card">
              <span>
                <CalendarDays size={13} /> From date
              </span>
              <input
                type="date"
                aria-label="From date"
                value={draft.date_from}
                onChange={(e) =>
                  setDraft({ ...draft, date_from: e.target.value })
                }
              />
            </label>
            <label className="filter-card">
              <span>
                <CalendarDays size={13} /> To date
              </span>
              <input
                type="date"
                aria-label="To date"
                value={draft.date_to}
                onChange={(e) =>
                  setDraft({ ...draft, date_to: e.target.value })
                }
              />
            </label>
            <label className="unit-toggle filter-card" title="Show every amount in rupees or in crores">
              <span className={unit === "full" ? "on" : ""}>₹</span>
              <input
                type="checkbox"
                role="switch"
                aria-label="Show amounts in crores"
                checked={unit === "crore"}
                onChange={(e) => setUnit(e.target.checked ? "crore" : "full")}
              />
              <i aria-hidden="true" />
              <span className={unit === "crore" ? "on" : ""}>Cr</span>
            </label>
            <Button
              variant="icon"
              type="button"
              className="refresh-round"
              aria-label="Refresh data"
              title="Refresh data"
              onClick={() => qc.invalidateQueries()}
            >
              <RefreshCw size={16} />
            </Button>
          </form>
          <Notices filter={filter} latestRun={bootstrap.run_id} />
          <DrillProvider>
            <div key={unit}>
              <Outlet />
            </div>
          </DrillProvider>
          {password ? (
            <PasswordDialog close={() => setPassword(false)} />
          ) : null}
        </main>
      </div>
    </Context.Provider>
  );
}

/** The scope in words, beside the run stamp: "All stores", "ABD", "Cluster X, 12 stores", "Region Y, 48 stores". */
function scopeText(f: Filter, rows: { store: string; region: string; cluster: string }[]): string {
  if (f.store) return f.store;
  const n = rows.filter((r) => (!f.region || r.region === f.region) && (!f.cluster || r.cluster === f.cluster)).length;
  if (f.cluster) return `Cluster ${f.cluster}, ${n} stores`;
  if (f.region) return `Region ${f.region}, ${n} stores`;
  return "All stores";
}
