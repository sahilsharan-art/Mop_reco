# V2 Page Speed, Cache and Page-State Persistence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every V2 screen opens fast, a screen that has been opened stays available (instantly, also after a refresh) for 30 minutes, and a screen left and re-entered looks exactly as the user left it.

**Architecture:** Measure first (server timing), then remove the waits in three layers: the wire (compression, self-hosted font, immutable static assets), the server (one single-flight, version-keyed response cache over the read endpoints), the browser (one query client with long-lived, abortable, persisted queries; prefetch of the next screens; a small persistent UI-state store so a screen keeps its tab, search, sort, page and open sections). Nothing about any figure changes.

**Tech Stack:** FastAPI + SQLAlchemy (PostgreSQL in production, SQLite in tests), TanStack Start / Router / Query 5.100.5 on Bun (built on the server only), Caddy. pytest for the server; vitest for the pure client modules.

**Spec:** the user's request of 2026-12-03: "Optimise each page for faster load ... after click all pages take so much time and cancel ... once loaded it should stay (cache) ... keep the page as it is even though the user clicks and comes back." It is reproduced as **Requirements** below, so the plan and its spec travel together.

## Requirements (the user's words, made checkable)

1. A page opened for the first time shows its shell and first figures in under 2 s and is complete in under 4 s at the full April-November period (warm server, one user).
2. A page opened again within 30 minutes appears instantly (first paint under 300 ms) from memory; after a browser refresh it still appears within 1 s from the session store.
3. Leaving a page while it is loading must not leave its request running to completion for nothing, and two identical requests must not both compute.
4. Returning to a page restores its tab, search text, status filter, sort, page offset, expanded rows / sections and scroll position.
5. A cached figure is never wrong: a manual match, a refund, a remark, a store reply, a master edit or a new run, made by anyone, is reflected within 60 s on every open screen and immediately on the screen of the person who made it.

## Global Constraints

- Figures, formulas and exports do not change (CLAUDE.md 6.9d, 6.14). Every task compares before/after output for the Summary matrix, the Store Task tiles and one Exceptions page to the paisa.
- Rule 2, no locking: nothing may freeze a business date; a cache is keyed by run and by data version, never by "the month is closed".
- Server responses keep `Cache-Control: no-store` (`app/api_v2.py` middleware): financial figures are never written to the browser's HTTP cache. Persistence is in `sessionStorage` only (per tab, cleared when the tab closes and at sign-out).
- One worker (`--workers 1` in `deploy/start_v2.ps1`): the in-process cache and write epoch are valid only while that holds; the plan records the condition in CLAUDE.md.
- Production deploy: the server's copies of some front-end files differ from the repository. Replace a file only after comparing its SHA-256 (line endings removed) with `git show HEAD:<path>`; otherwise patch in place with anchored edits and assert each anchor occurs exactly once (this is how Screen.tsx, FloatPage.tsx and table-utils.ts were deployed on 2026-12-03). Back up every replaced file and the old `dist` to `D:\Citykart_Applications\backup_pre_<task>`. Build on the server (`bun run build`), restart only V2 (`deploy\stop_v2.ps1`, `deploy\start_v2.ps1 -Detached`).
- New SQL is also run on PostgreSQL, not only on the SQLite the tests use (CLAUDE.md 6.48).
- Dates are never hardcoded (rule 8). Money display rules (Rs / Cr switch) are untouched.
- Exact dependency versions (`==`/exact), as in `package.json` and `requirements*.txt`.

## Review Focus

1. **Someone else records a match, refund, remark or run while a screen is open.** The server cache must not outlive the change, and an open screen must refresh within 60 s (tests in Task 3 and Task 5).
2. **Sign-out on a shared PC.** The persisted query cache and the UI-state store must be empty after sign-out and after a 401 (tests in Task 5 and Task 7).
3. **The filter changes while a request is in flight.** The late answer must not overwrite the new view, and the aborted request must not show an error toast (test in Task 5).
4. **A new run completes while the page is open.** No screen may mix figures of two runs; the version change drops every cached screen (tests in Task 3 and Task 5).
5. **A build with a different response shape meets a cache written by the old build.** The persisted cache must be discarded by a build buster, never crash a screen (test in Task 5).

---

## File Structure

| File | Responsibility |
|---|---|
| `app/api_v2_timing.py` (new) | Server-Timing header, slow-request log, per-route aggregation helpers |
| `scripts/v2_timing_report.py` (new) | p50 / p95 / max per route template from the timing log |
| `app/api_v2_cache.py` (new) | `DataVersion` (run + write epoch + match / refund fingerprints), single-flight TTL response cache, `GET /data-version` |
| `app/api_v2.py` (modify) | install timing + epoch middleware; wrap the heavy read routes with the cache |
| `app/api_v2_gaps.py`, `api_v2_drill*.py` (modify) | wrap their read routes with the same cache helper |
| `deploy/Caddyfile.mop_v2` (modify) | `encode zstd gzip`; immutable cache header for `/assets/*` |
| `frontend/src/lib/queryClient.ts` (new) | the one `QueryClient`, defaults, persister, buster, sign-out clear |
| `frontend/src/lib/api.ts` (modify) | abort signal through `api()`, `screenQuery` / `apiQuery` / `noticesQuery` use `queryFn({signal})` |
| `frontend/src/lib/prefetch.ts` (new) | which queries each screen needs; hover / idle prefetch |
| `frontend/src/lib/uiState.ts` (new) | `useUiState(key, initial)` store backed by memory + `sessionStorage`; scroll memory |
| `frontend/src/components/Workspace.tsx` (modify) | nav `preload="intent"`, idle prefetch, data-version poll, sign-out clear |
| `frontend/src/components/Screen.tsx`, `screens/*.tsx` (modify) | replace local `useState` of page state by `useUiState`; section skeletons |
| `frontend/src/styles.css`, `frontend/src/routes/__root.tsx` (modify) | self-hosted Manrope, skeleton styles |
| `frontend/tests/*.test.ts` (new) | vitest for `uiState`, `queryClient` persistence rules, `prefetch` maps |
| `docs/PERF_V2.md` (new), `CLAUDE.md` (modify) | before / after numbers; rules that now hold |

---

### Task 1: Measure first - server timing and a per-route report

**Files:**
- Create: `app/api_v2_timing.py`, `scripts/v2_timing_report.py`, `tests/test_v2_timing.py`
- Modify: `app/api_v2.py` (install the middleware next to the existing `security` middleware)

**Interfaces:**
- Produces: `install_timing(app, log_path: Path, slow_ms: int = 500) -> None` (adds an HTTP middleware that sets `Server-Timing: app;dur=<ms>` and appends `{"t": iso, "route": "<template>", "method": ..., "ms": ..., "status": ..., "bytes": ...}` JSON lines to `log_path` for every request slower than `slow_ms` and for a 1-in-20 sample of the others); `summarise(lines: Iterable[str]) -> list[dict]` returning `route, n, p50, p95, max` sorted by p95 descending.

- [ ] **Step 1: Write the failing tests** in `tests/test_v2_timing.py` using the `setup` / `login` fixtures of `tests/test_api_v2.py`: `test_every_response_carries_server_timing` (GET `/api/mop/health` has `Server-Timing` matching `app;dur=\d+(\.\d+)?`); `test_a_slow_request_is_logged_with_its_route_template_not_its_path` (install with `slow_ms=0`, GET `/api/mop/tasks/1/history`, the log line's `route` is `/api/mop/tasks/{task_id}/history`); `test_summarise_orders_by_p95` (three synthetic lines per route, assert order and the p50 / p95 values).
- [ ] **Step 2: Run** `python -m pytest tests/test_v2_timing.py -q` - expect FAIL (module missing).
- [ ] **Step 3: Implement** `install_timing` and `summarise` in `app/api_v2_timing.py` (route template from `request.scope["route"].path` after `call_next`; write with a lock; never raise into the request). Call `install_timing(app, cfg.base_dir / "logs" / "v2_timing.log")` in `create_app`. `scripts/v2_timing_report.py` reads the log, prints the table, takes `--since <ISO>`.
- [ ] **Step 4: Run** the tests - expect PASS.
- [ ] **Step 5: Deploy** (API file replace after hash check; restart V2), then have the operator use every tab once at the full period; run `scripts/v2_timing_report.py` on the server and paste the table into `docs/PERF_V2.md` as **BEFORE**. This is the baseline every later task is compared to.
- [ ] **Step 6: Commit** - `git commit -m "V2: Server-Timing header and a slow-request log with a per-route report"`.

### Task 2: The wire - compression, self-hosted font, immutable static assets

**Files:**
- Modify: `deploy/Caddyfile.mop_v2`, `frontend/package.json`, `frontend/bun.lock`, `frontend/src/routes/__root.tsx`, `frontend/src/styles.css`, `frontend/serve.ts` (only if it sets its own cache headers)

**Interfaces:** none consumed or produced.

- [ ] **Step 1: Caddy.** Inside `:{$MOP_V2_PORT} { ... }` add `encode zstd gzip` before the handlers, and for the React host `header /assets/* Cache-Control "public, max-age=31536000, immutable"` (file names are content-hashed by Vite). Do not touch the `/api/mop/*` handler (its `no-store` stays).
- [ ] **Step 2: Font.** Add `@fontsource-variable/manrope` at an exact version with `bun add`; import it once in `__root.tsx`; delete the two `fonts.googleapis.com` entries from `links` and the `font-family` fallback stays `system-ui`. Reason recorded in the commit: the Google stylesheet is render-blocking and the server network has no outbound access (CLAUDE.md 6.14 notes the same for Material Icons).
- [ ] **Step 3: Verify** after the server build: response of `/assets/<main>.js` has `Content-Encoding: zstd` or `gzip` and the immutable header; a signed-in page makes zero requests to `fonts.googleapis.com` / `fonts.gstatic.com` (browser Network tab); transferred size of the first page falls (record both numbers in `docs/PERF_V2.md`).
- [ ] **Step 4: Commit** - `git commit -m "V2 transport: compress responses, self-host the font, cache hashed assets for a year"`.

### Task 3: The server cache - one version, one single-flight cache, a `/data-version` route

**Files:**
- Create: `app/api_v2_cache.py`, `tests/test_v2_cache.py`
- Modify: `app/api_v2.py` (epoch middleware, route wrapping, `/data-version`), `app/api_v2_gaps.py`, `app/api_v2_drill2.py` (wrap read routes)

**Interfaces:**
- Produces:
  - `class DataVersion` with `current(session) -> str` (a short hash of: latest completed run id; the in-process write `epoch`; `match_state` tuple; refund `(count, max id)`) and `bump() -> None` (epoch += 1).
  - `class ResponseCache(ttl_seconds: int = 120, max_items: int = 200)` with `get_or_compute(key: tuple, version: str, compute: Callable[[], Any]) -> Any` - returns the stored payload when the key and version match and it is younger than the TTL; otherwise computes once (concurrent callers for the same key wait for the first, a "single flight"), stores and returns; an entry stored under another version is dropped.
  - `def cached(cache, versioner, route_name: str)` decorator for a read route: key = `(route_name, run_id, sorted query items, user's region/cluster scope)`.
  - `GET /api/mop/data-version` -> `{"run_id": int | null, "version": str}` (signed-in only, no cache, a few ms).
- Consumes: `match_state(s)` already in `api_v2.py`.

- [ ] **Step 1: Write the failing tests** in `tests/test_v2_cache.py`: `test_second_identical_request_is_served_without_recomputing` (monkeypatch a counter into the wrapped engine call; two GETs of `/api/mop/summary/task-types`; counter 1); `test_a_write_makes_the_next_read_recompute` (GET, POST a task remark, GET; counter 2); `test_recording_a_manual_match_changes_the_version` (call `DataVersion.current` before / after `mm.record`); `test_a_new_completed_run_changes_the_version_and_drops_old_entries`; `test_two_concurrent_identical_requests_compute_once` (two threads, barrier inside `compute`, counter 1); `test_cache_is_scoped_per_filter_and_scope` (store=A vs store=B are different keys); `test_data_version_route_needs_a_sign_in_and_returns_the_hash`; `test_entries_expire_after_the_ttl` (inject a clock).
- [ ] **Step 2: Run** - expect FAIL.
- [ ] **Step 3: Implement** `DataVersion`, `ResponseCache`, `cached` in `app/api_v2_cache.py`; add an HTTP middleware that calls `bump()` after any non-GET response with status < 400; register `/data-version`. Wrap, in this order, the routes the Task 1 report ranks slowest; start with `/summary`, `/summary/by-date`, `/summary/tables`, `/summary/matched`, `/summary/task-types`, `/summary/task-stores`, `/tasks`, `/float`, `/cash`, `/exceptions`. The response body is the already-`clean()`ed payload, so a hit costs one dict lookup. Leave every POST and every export route uncached.
- [ ] **Step 4: Run** the tests plus `tests/test_api_v2.py tests/test_v2_gaps.py tests/test_v2_audit_fixes.py tests/test_v2_drill.py` - expect PASS.
- [ ] **Step 5: Prove nothing moved.** On the server, call the wrapped engines for the full period before and after and compare the JSON (script `scripts/audit_cache_equivalence.py`: runs each wrapped route function with the cache off and on and asserts equal payloads).
- [ ] **Step 6: Record** the epoch / one-worker condition in CLAUDE.md (new section 6.49, drafted in Task 9) and commit - `git commit -m "V2 server: version-keyed single-flight response cache and /data-version"`.

### Task 4: Fix what the measurements say is slow

**Files:** decided by Task 1's table; the candidates, in the order the 2026-11-25 audit measured them: the `/summary` payload (4.6 s cold), `/float` (1.3 s), the open-bills page and its pairing assignment, the Store Task tiles over `store_tasks`.

**Gate:** act only on routes whose warm p95 in the Task 1 report is above 1.0 s after Task 3.

- [ ] **Step 1: For each such route** run `EXPLAIN (ANALYZE, BUFFERS)` of its heaviest query on PostgreSQL (read-only, through `scripts/run_in_app_env.ps1`) and save the plan in `docs/PERF_V2.md`.
- [ ] **Step 2: Write the failing test** that pins the behaviour of the fix (same rows, same totals as the unfixed query on the synthetic fixture) before changing the query.
- [ ] **Step 3: Apply the smallest fix that the plan supports**, in this preference order: an index through `db._ADDED_INDEXES` and `scripts/add_indexes.py`; a SQL aggregate instead of rows pulled into pandas; a run-time aggregate table written by a run stage and read by the route (the pattern of `store_day_agg`, `txn_day_agg`, CLAUDE.md 6.14). A new aggregate table is filled by `scripts/backfill_<name>.py` for the latest run so no re-run is needed.
- [ ] **Step 4: Prove equivalence** with `scripts/compare_two_runs.py` style checks (before / after payloads equal to the paisa) and re-run the timing report; the route's warm p95 must be under 1.0 s.
- [ ] **Step 5: Commit** one route per commit.

### Task 4a: The MDR totals are computed once per run (measured: `/drill/mdr` 20.0 s)

**Files:**
- Create: `app/mop_reco/gateway_frame.py` (the gateway-row builder, MOVED unchanged out of `app/api_v2_drill.py`), `app/mop_reco/gateway_agg.py`, `scripts/backfill_gateway_day_agg.py`, `tests/test_gateway_agg.py`
- Modify: `app/mop_reco/db.py` (new model), `app/mop_reco/runs.py` (new stage), `app/api_v2_drill.py` (import the moved names; `/drill/mdr` reads the table)
- Test: `tests/test_v2_drill.py` keeps passing unchanged

**Interfaces:**
- Produces: `GatewayDayAgg` (table `gateway_day_agg`: `run_id`, `business_date` str ISO, `store`, `gateway`, `channel`, `mode`, `transactions` int, `gross`, `mdr`, `gst`, `net` floats; index `(run_id, business_date, store)`); `gateway_frame.gateway_frame(session, run_id: int, lo: date, hi: date, with_ids: bool, store: str | None = None) -> tuple[DataFrame, list[str]]` (identical result to today's function when `store` is None); `gateway_agg.persist(session, run_id: int, date_from: date, date_to: date) -> int` (rows written; replaces the run's rows; builds month by month so memory stays bounded); `gateway_agg.small_frame(session, run_id: int, lo: date, hi: date, scope) -> tuple[DataFrame, list[str]] | None` returning the same `small` frame and `notes` that `aggregated()` builds today (or `None` when the table holds no rows for the run - an older run), with the store scope applied in SQL by `store_scope.clause`.
- Consumes: `store_scope.clause`, the existing `_bajaj_modes` (moved with the builder), `runs._stage`.

- [ ] **Step 1: Write the failing tests** in `tests/test_gateway_agg.py`, building a small synthetic warehouse (a few days of Paytm / Axis / Bajaj parquet files for three stores incl. a null store, a Paytm row whose payment mode is neither UPI nor card, a non-SUCCESS row, a Bajaj row with and without a matched bill) the way `tests/test_v2_drill.py` does: `test_persisted_small_frame_equals_the_live_one_for_every_period_and_scope` (full period, a sub-period, one store, a region-style tuple of stores: `small` frames equal after sorting, `notes` equal text for text); `test_rows_are_written_once_per_run_and_replaced_on_a_second_persist`; `test_an_older_run_with_no_rows_returns_none`; `test_the_route_gives_the_same_json_before_and_after_the_table_exists` (`/drill/mdr?mode=digital|card|upi`, bytes equal).
- [ ] **Step 2: Run** `python -m pytest tests/test_gateway_agg.py -q` - expect FAIL.
- [ ] **Step 3: Implement.** Move `gateway_frame` and its private helpers (`_dates`, `_files`, `_bajaj_modes`, `_num`, `_store`, the constants they use) to `mop_reco/gateway_frame.py` verbatim, re-import them in `api_v2_drill.py` under the same names (existing tests import them from there). `persist` loops over calendar months of `[date_from, date_to]`, calls `gateway_frame(..., with_ids=False)`, and groups by `(business_date, store, gateway, channel, mode)` INCLUDING the rows the route later excludes (Paytm mode `other`, Bajaj `unclassified`), because the route's notes are derived from them; `small_frame` rebuilds today's `notes` strings from those rows (count and rupees of `other` Paytm and `unclassified` Bajaj in the period, the Bajaj no-GST line) and returns `small` without the `other` rows. Register stage `persist_gateway_day_agg` in `runs.run_reconciliation` right after `persist_mop_day_agg` (needs the saved R1 lines for Bajaj modes); `scripts/backfill_gateway_day_agg.py [run_id]` brings an existing run forward (pattern: `scripts/backfill_txn_day_agg.py`). `/drill/mdr` calls `small_frame` first and falls back to today's `aggregated()` when it returns `None`.
- [ ] **Step 4: Run** the new tests, `tests/test_v2_drill.py`, `tests/test_v2_drill2.py` - expect PASS.
- [ ] **Step 5: Backfill and prove on the server** (controller): run the backfill for the latest run, then compare `/drill/mdr` for digital / card / upi at the full period and one month against the live path (same script as the equivalence test, read-only); the route must answer in under 1 s warm. Record the numbers in `docs/PERF_V2.md`.
- [ ] **Step 6: Commit** - `git commit -m "V2: gateway MDR totals computed once per run (gateway_day_agg); /drill/mdr reads them"`.

### Task 4b: The store's MDR transactions read only that store (measured: `/drill/mdr/transactions` 21.3 s)

**Files:** Modify `app/mop_reco/gateway_frame.py`, `app/api_v2_drill.py`; Test `tests/test_gateway_agg.py`.

**Interfaces:**
- Produces: `gateway_frame(..., store=<code>)` reads each warehouse partition with a parquet filter on the store column (`pd.read_parquet(path, columns=..., filters=[("store", "==", code)])`) before the transforms; a store of `UNMAPPED` (null / blank store) keeps the full read, because a null / blank match cannot be pushed down. New `gateway_frame.transactions_page(session, run_id, lo, hi, store, mode, limit) -> tuple[DataFrame, int]` returning the newest `limit` rows (sort: `business_date` desc, `gateway`, `txn_id`) and the total row count of that store and mode in the period, reading partitions NEWEST FIRST and stopping once `limit` rows are in hand; the total comes from `gateway_agg` (sum of `transactions` for that store and mode) or, for an older run with no table, from a full pass.
- Consumes: Task 4a's `GatewayDayAgg`, `gateway_agg.small_frame`.

- [ ] **Step 1: Failing tests:** `test_store_pushdown_gives_the_same_rows_as_the_full_read` (every mode, a store with rows on several days, the UNMAPPED store); `test_newest_first_page_equals_the_head_of_the_full_sort` (limit smaller than the rows, and a date cut mid-way: all of that date's rows are included before the head is taken); `test_total_equals_the_full_count`; `test_the_route_gives_the_same_json_as_before` (`/drill/mdr/transactions`, bytes equal).
- [ ] **Step 2-4:** run (FAIL), implement (replace the `build()` inside `mdr_transactions`; keep the `MAX_TXN_ROWS` truncation flag), run (PASS) with `tests/test_v2_drill.py`.
- [ ] **Step 5: Prove on the server:** time `/drill/mdr/transactions` for the three largest stores at the full period, cold and warm (target under 3 s cold, instant warm through Task 3's cache).
- [ ] **Step 6: Commit** - `git commit -m "V2: MDR transactions of a store read only that store, newest first"`.

---

### Task 5: The browser cache - one query client, abortable, persisted, version-aware

**Files:**
- Create: `frontend/src/lib/queryClient.ts`, `frontend/tests/queryClient.test.ts`
- Modify: `frontend/package.json` (exact versions of `@tanstack/react-query-persist-client`, `@tanstack/query-sync-storage-persister`, dev `vitest`), `frontend/src/router.tsx`, `frontend/src/lib/api.ts`, `frontend/src/components/Workspace.tsx`

**Interfaces:**
- Produces:
  - `makeQueryClient(): QueryClient` with defaults `staleTime: 5 * 60_000`, `gcTime: 30 * 60_000`, `retry: false`, `refetchOnWindowFocus: false`, `refetchOnMount: false` for fresh data, `placeholderData: keepPreviousData`.
  - `shouldPersist(key: readonly unknown[], bytes: number): boolean` - true only for keys starting `"screen"` or `"notices"`, false above 2 MB.
  - `persistBuster(buildId: string, dataVersion: string): string`.
  - `clearPersistedCache(): void` (removes the sessionStorage entry, called at sign-out and on any 401).
  - `useDataVersionWatcher(): void` - polls `GET /data-version` every 60 s (and on tab focus) and calls `queryClient.invalidateQueries({ queryKey: ["screen"] })` and `["notices"]` when the version string changes.
  - `api<T>(path, options?: RequestInit & { signal?: AbortSignal })` unchanged in shape; `screenQuery`, `apiQuery`, `noticesQuery` pass TanStack's `signal` into it.
- Consumes: `/data-version` from Task 3; a build id constant injected by Vite (`import.meta.env.VITE_BUILD_ID`, set from `git rev-parse --short HEAD` in `deploy` build step or `Date.now()` fallback).

- [ ] **Step 1: Write the failing tests** (vitest) in `frontend/tests/queryClient.test.ts`: `shouldPersist` truth table; `persistBuster` changes with either argument; `clearPersistedCache` empties the storage key; the watcher, given two different versions, invalidates `["screen"]` once and given the same version does nothing; an aborted fetch does not surface as an error (`isAbortError(e)` true for `DOMException` name `AbortError`).
- [ ] **Step 2: Run** `bun run test` (add `"test": "vitest run"` to `package.json`) - expect FAIL.
- [ ] **Step 3: Implement** the module and wire it: `router.tsx` builds the client with `makeQueryClient()` and wraps it with `persistQueryClient({ queryClient, persister, maxAge: 30 * 60_000, buster, dehydrateOptions: { shouldDehydrateQuery: q => shouldPersist(q.queryKey, size(q)) } })`; `Workspace.tsx` mounts `useDataVersionWatcher()` and calls `clearPersistedCache()` in the sign-out handler and in the 401 branch of `api()`; after every successful POST / PUT / DELETE the existing code already calls `invalidateQueries` - keep it, it makes the writer's own screen immediate.
- [ ] **Step 4: Run** the tests - expect PASS; `bun run build` on the server succeeds.
- [ ] **Step 5: Verify in the browser** (operator): open Summary, Store Task, Float; refresh the browser - each appears from the session store before any network response (Network tab shows the data requests only revalidating after staleTime); sign out and sign in as another user - no figure of the first user appears.
- [ ] **Step 6: Commit** - `git commit -m "V2 client: one query client - 5 min fresh, 30 min kept, abortable, persisted, version-aware"`.

### Task 6: Prefetch - open the next screen before it is clicked

**Files:**
- Create: `frontend/src/lib/prefetch.ts`, `frontend/tests/prefetch.test.ts`
- Modify: `frontend/src/components/Workspace.tsx`, `frontend/src/routes/_workspace.*.tsx` (loaders)

**Interfaces:**
- Produces: `screenQueries(screen: ScreenKey, filter: Filter): QueryOptions[]` - the exact list of queries (same keys the screen's components use) for `"summary" | "tasks" | "cash" | "float" | "exceptions" | "cms" | "matching" | "refunds" | "runs"`; `prefetchScreen(qc: QueryClient, screen, filter, opts?: { priority: "intent" | "idle" }): Promise<void>`; `scheduleIdlePrefetch(qc, current: ScreenKey, filter): () => void` (returns a cancel function; prefetches the other screens one at a time using `requestIdleCallback`, skipped when `navigator.connection?.saveData` is true, cancelled on filter change).
- Consumes: the query option builders in `lib/api.ts`.

- [ ] **Step 1: Write the failing tests** in `frontend/tests/prefetch.test.ts`: `screenQueries("tasks", f)` includes the keys of the tiles, the type table, the store-wise summary and the register page 0 (assert the key strings); `prefetchScreen` calls `qc.prefetchQuery` once per query and does not refetch a fresh one; `scheduleIdlePrefetch` returns a function that stops the remaining prefetches.
- [ ] **Step 2: Run** - expect FAIL.
- [ ] **Step 3: Implement**; in `Workspace.tsx` give each nav `Link` `preload="intent"` plus `onMouseEnter` / `onFocus` -> `prefetchScreen(..., "intent")`; after the current screen's own queries settle, call `scheduleIdlePrefetch`. In each route file move the first fetch into the route `loader` (`ensureQueryData` for the screen's queries in `Promise.all`) so the nested section queries (today a waterfall: matrix first, then tables, then by-date, then matched) start together.
- [ ] **Step 4: Run** tests - expect PASS; **verify** in the browser that clicking Store Task right after Summary makes no new request for data fetched during idle, and that the Network waterfall of Summary shows its section requests starting together.
- [ ] **Step 5: Commit** - `git commit -m "V2 client: prefetch on intent and when idle; load a screen's queries in parallel"`.

### Task 7: Keep the page as the user left it

**Files:**
- Create: `frontend/src/lib/uiState.ts`, `frontend/tests/uiState.test.ts`
- Modify: `frontend/src/components/Screen.tsx`, `screens/ExceptionsPage.tsx`, `ExceptionPairing.tsx`, `FloatPage.tsx`, `CmsPage.tsx`, `MatchingPage.tsx`, `RefundsPage.tsx`, `UploadsPage.tsx`, `SummaryTables.tsx`, `TaskSummary.tsx`, `Workspace.tsx`

**Interfaces:**
- Produces: `useUiState<T>(key: string, initial: T): [T, (v: T | ((p: T) => T)) => void]` (module-level `Map` mirrored to `sessionStorage` under `mop.ui.<key>`; JSON-serialisable values only; `Set` is stored as an array through the helper `useUiSet(key)`); `clearUiState(): void` (called at sign-out); `useScrollMemory(routeKey: string): void` (saves `window.scrollY` on leave, restores after the first non-skeleton paint).
- State moved to `useUiState` (key = `<screen>.<field>`): Screen: `status`, `sort`, `searchInput`, `page`, `master`, `localSort`; ExceptionsPage / ExceptionPairing: `tab`, `offset`, filters; FloatPage: `view`, `offset`, `search`; CmsPage: selected store / period; MatchingPage and RefundsPage: tab and form drafts; UploadsPage: filters; SummaryTables: open dates and the matched page offset; TaskSummary / TaskDashboard: open task types.

- [ ] **Step 1: Write the failing tests** (vitest): `test_value_survives_unmount_and_remount` (two `useUiState` renders with the same key share the value), `test_value_survives_a_reload` (re-import the module with the storage preset), `test_clearUiState_empties_memory_and_storage`, `test_a_set_round_trips`, `test_a_value_that_is_not_json_is_ignored_not_thrown`.
- [ ] **Step 2: Run** - expect FAIL.
- [ ] **Step 3: Implement** `uiState.ts` and replace the listed `useState` calls file by file, one commit per screen so each can be reverted alone. A reset happens only on an explicit "Clear filters" and on sign-out.
- [ ] **Step 4: Run** tests - expect PASS; **verify** in the browser for each screen: change the tab, type a search, open a store-wise row, scroll, go to another tab and back - identical; refresh - identical; sign out - back to defaults.
- [ ] **Step 5: Commit** per screen.

### Task 8: Feel faster while it loads

**Files:**
- Modify: `frontend/src/router.tsx` (`defaultPendingMs`, `defaultPendingMinMs`), `frontend/src/components/Screen.tsx`, `screens/SummaryView.tsx`, `frontend/src/styles.css`

**Interfaces:**
- Produces: `<Skeleton rows={n} />` in `components/ui.tsx` (a CSS-only shimmer block, no data).

- [ ] **Step 1:** Replace the full-page "Loading…" with the page shell: set `defaultPendingMs: 1500` so a cached or prefetched screen never flashes it, and render `Skeleton` blocks in each section (`TaskDashboard`, `StoreWiseSummary`, `MatchStrip`, `ByDate`) while its query is pending. The main `useSuspenseQuery` of `Screen` stays; sections stay `useQuery` with `placeholderData: keepPreviousData`.
- [ ] **Step 2: Verify** in the browser at the full period with the cache cleared: the Summary heading and filters paint immediately, sections fill in as they arrive, no layout jump larger than the skeleton height.
- [ ] **Step 3: Commit** - `git commit -m "V2: page shell paints at once; sections show skeletons while they load"`.

### Task 9: Deploy, measure again, write down the rules

**Files:**
- Create: `docs/PERF_V2.md` (AFTER table next to BEFORE)
- Modify: `CLAUDE.md` (section 6.49)

- [ ] **Step 1: Deploy** each task as it lands, with the Global Constraints procedure (hash check, backup, in-place patch where the server file differs, server build, V2 restart only). After the last task run the Task 1 report again at the full period.
- [ ] **Step 2: Acceptance run** by the operator against the Requirements: (1) first open of each screen, shell < 2 s and complete < 4 s; (2) reopen within 30 min is instant and a refresh restores it; (3) clicking through all tabs quickly leaves no long-running duplicate in the timing log (count of identical concurrent requests = 0); (4) page state restored on every screen; (5) a manual match recorded by one user appears on another user's open Summary within 60 s. Record the numbers in `docs/PERF_V2.md`; any miss is a task, not a footnote.
- [ ] **Step 3: Write CLAUDE.md 6.49**: the cache layers and their keys; `no-store` kept and why; the one-worker condition (a second worker needs the write epoch moved into the database); the persisted cache is `sessionStorage`, 30 minutes, cleared at sign-out; the staleness bound (60 s for another user's change, TTL 120 s for a change made by a script or the Streamlit dashboard, which bypass the epoch); the deploy-by-hash rule for front-end files.
- [ ] **Step 4: Commit and push** - `git commit -m "V2 performance: measured results and the rules that now hold"`.

---

## Self-review

- **Spec coverage:** Requirement 1 -> Tasks 1-4, 6, 8; 2 -> Tasks 3, 5; 3 -> Tasks 3 (single-flight) and 5 (abort); 4 -> Task 7; 5 -> Tasks 3 and 5 (version, poll, invalidate on write). Each Review Focus line has its test in the owning task (3, 5, 7).
- **Types:** `DataVersion.current` / `bump`, `ResponseCache.get_or_compute`, `cached`, `makeQueryClient`, `shouldPersist`, `persistBuster`, `clearPersistedCache`, `useDataVersionWatcher`, `screenQueries`, `prefetchScreen`, `scheduleIdlePrefetch`, `useUiState`, `useUiSet`, `clearUiState`, `useScrollMemory` are each defined once and used with the same names.
- **Known gap, stated:** Task 4 is gated on the Task 1 measurements on purpose; guessing which query is slow is how the earlier Summary fix was found to be 19x better only after it was measured (CLAUDE.md 6.14).
- **Proportion:** nine tasks for three layers; bodies appear only where the signature and tests do not determine them.
