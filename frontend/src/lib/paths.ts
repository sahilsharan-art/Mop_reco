// The request path of every screen query that is prefetched (lib/prefetch.ts). Pure functions, no React: the screens and the prefetcher call
// the SAME builder, so a prefetched key is exactly the key the screen asks for (a different string would be a cache miss and a second request).
import { params, type Filter } from "./api";

export const PAGE_SIZE = 50;
/** Store Task shows every task in the period (no 50-row pages). The API refuses more than this many in one read (api_v2.TASKS_ROWS_MAX); the
 * screen says so when the list is longer than it and Export carries the whole filtered population. */
export const TASKS_ROWS_MAX = 10000;
export const TASKS_DEFAULT_SORT = "Overdue first, oldest due";
export const EXCEPTIONS_DEFAULT_SORT = "Amount (high to low)";
export const FLOAT_DEFAULT_VIEW = "unremarked";

/** What the generic Screen holds in state; every field has the value the screen opens with. */
export interface ScreenState {
  page?: number;
  search?: string;
  status?: string;
  sort?: string;
  master?: string;
  /** Store Task only: one task type (open_bill / cms_not_done / high_float), and the task business date range inside the sidebar period. */
  type?: string;
  dateFrom?: string;
  dateTo?: string;
}

/** The main read of the generic Screen (summary, tasks, cash, exceptions register, users, ...). `params` drops empty values. */
export function screenPath(kind: string, filter: Filter, state: ScreenState = {}): string {
  if (kind === "masters") return `/masters/${state.master ?? "store"}`;
  const all = kind === "tasks";
  const extra = {
    offset: all ? 0 : (state.page ?? 0) * PAGE_SIZE,
    limit: all ? TASKS_ROWS_MAX : PAGE_SIZE,
    ...(kind === "tasks"
      ? {
          search: state.search ?? "",
          status: state.status ?? "",
          sort: state.sort || TASKS_DEFAULT_SORT,
          task_type: state.type ?? "",
          bdate_from: state.dateFrom ?? "",
          bdate_to: state.dateTo ?? "",
        }
      : {}),
    ...(kind === "exceptions" ? { status: state.status ?? "", sort: state.sort || EXCEPTIONS_DEFAULT_SORT } : {}),
  };
  return `/${kind}?${params(filter, extra)}`;
}

export const summaryTablesPath = (filter: Filter) => `/summary/tables?${params(filter)}`;
export const summaryByDatePath = (filter: Filter) => `/summary/by-date?${params(filter)}`;
/** Every store-day row of the period in one read, for the by-date sheet's Expand all. */
export const summaryByDateStoresPath = (filter: Filter) => `/summary/by-date/stores?${params(filter)}`;
export const taskTypesPath = (filter: Filter) => `/summary/task-types?${params(filter)}`;
export const exceptionStripPath = (filter: Filter) => `/summary/exception-strip?${params(filter)}`;
export const taskStoresPath = (filter: Filter) => `/summary/task-stores?${params(filter)}`;
export const cmsPath = (filter: Filter) => `/cms?${params(filter)}`;
export const refundsPath = (filter: Filter) => `/refunds?${params(filter)}`;

export function floatPath(filter: Filter, state: { view?: string; offset?: number; limit?: number } = {}): string {
  return `/float?${params(filter, { view: state.view ?? FLOAT_DEFAULT_VIEW, offset: state.offset ?? 0, limit: state.limit ?? PAGE_SIZE })}`;
}

export function matchingPath(filter: Filter, state: { tab?: string; search?: string; offset?: number } = {}): string {
  return `/matching?${params(filter)}&register=${(state.tab ?? "bills") === "bills" ? "bills" : "manual"}&search=${encodeURIComponent(state.search ?? "")}&offset=${state.offset ?? 0}`;
}

export function exceptionBillsPath(filter: Filter, state: { status?: string; sort?: string; offset?: number } = {}): string {
  return `/exceptions/bills?${params(filter, { status: state.status ?? "", sort: state.sort ?? EXCEPTIONS_DEFAULT_SORT, offset: state.offset ?? 0, limit: PAGE_SIZE })}`;
}
