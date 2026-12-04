# Summary Dashboard Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The V2 Summary page looks like the operator's mockup (`docs/superpowers/specs/2026-12-04-summary-mockup.webp`): an alert strip, a two-column card grid (Particulars | Store Tasks, Cash Position | Store Exposure), three collapsed sections in one row, dark-blue card headers, and a restyled filter row and tab bar, all on real data.

**Architecture:** One new read endpoint feeds the alert strip and the Exceptions tab badge; the Summary body is rebuilt as a grid of card components that reuse the existing data (`/summary`, `/summary/task-types`, `/summary/tables`, the by-date / matched / data-notes sections) and their drill-downs; the shared header band, filter row and tab bar get new styling. No figure, formula or drill-down changes.

**Tech Stack:** FastAPI + SQLAlchemy (PostgreSQL in production, SQLite in tests), React 19 / TanStack Router + Query, lucide-react icons, Bun on the server (no Node on the dev PC: front-end checks run with `bash <scratchpad>/fe_check.sh`).

**Spec:** the operator's mockup `docs/superpowers/specs/2026-12-04-summary-mockup.webp` and these answers given in chat on 2026-12-04: scope = the Summary page plus the shared header / filter bar / tab bar (the other tabs keep their content); alert-strip categories = "My proposal" with the cash card counting stores whose net short/excess shortage exceeds a configurable limit (default Rs 5,000); tab badge = open exceptions, abbreviated.

## What the mockup shows (the builder reads the image; this is the checklist)

1. **Header band** (brand banner, user name, Administrator pill, search / sign-out icons) - already exists, keep.
2. **Tab bar**: pill tabs with icons; the active tab is solid navy; **Exceptions carries a red round badge** with the open-exception count.
3. **Filter row**: five white cards with a small icon + caption (Region, Cluster, Store, From date, To date) and a sixth with the `Rs Cr` switch and a round refresh button.
4. **Exceptions strip** (full width, light red gradient): warning triangle + "Exceptions"; three items separated by dividers: "Cash Shortage / Excess - N Stores", "Bill Reconciliation Pending - N Stores", "Others - N Store"; a white "View Details" button at the right.
5. **Row 1, two cards**: left "Particulars Reconciliation" (navy header, an "All Amounts in Rs Cr" pill; table Particulars | Total Sale | UPI | Card | Total Digital | Total Cash; rows Sale (with % under UPI/Card/Digital/Cash), Collected, Receivable highlighted amber with red underlined links); right "Store Tasks" (navy header with "View All ->"; three tinted tiles: blue Open Bill, green CMS Not Done, orange High Float, each with an icon, a big number, a second figure, a caption and a "View" button).
6. **Row 2, two cards**: left "Cash Position" (teal header) with two sub-panels CASH AT STORE (Opening Balance, Cash Sale, Cash Deposit, Net Cash Expense, then a green "Closing Balance at Store" bar) and CASH WITH AGENCY (Cash Handed Over, Cash Credited by Bank, then an amber "Cash Receivable" bar); right "Store Exposure" (navy header with a "Search Store..." box, a page-size select (25), a "1 - 25 of 232" label and previous / next buttons; table Store | Total Sale | Digital Sale | Digital Received | Digital Receivable | Cash Receivable | Closing Balance; closing balance cells tinted green when positive).
7. **Row 3, three collapsed cards** in one row: "Store-wise sale and cash - by business date", "Matched bills", "Data notes", each with an icon and a chevron.

## Global Constraints

- No figure, formula, filter, drill-down or export changes: every number on the new page equals the number the old page showed (CLAUDE.md 6.9d, 6.14, 6.48). Click-throughs on the matrix, the cash statements, the strips and the tables keep working.
- The `Rs Cr` switch keeps its meaning (`lib/unit.ts`, `money()`): the mockup's "Rs 1,091.84" style is what the existing Crore mode already prints; do not hardcode units or the mockup's sample numbers.
- **A cash receivable is never shown negative** (CLAUDE.md 6.9d): the mockup's red "-0.000 Cr" must not appear; negative values are floored to 0 on screen as today.
- The two risks are never added together (CLAUDE.md 6.9a): the strip shows three separate store counts, no combined "at risk" total.
- The removed panels: the mockup has no "Collection health", "Risk distribution" or "Payment mix" cards; they leave the Summary page (their code is deleted, not left unused).
- Responsive: two columns from 1100 px up; below that every card stacks to one column and the strip wraps; the tab bar and filter row scroll or wrap without horizontal page overflow at 375, 768, 1024 and 1366 px.
- Performance: no extra blocking fetch on first paint; every new query uses the shared path builders (`lib/paths.ts`), is prefetched where the Summary is (`lib/prefetch.ts`) and shows a `Skeleton` while loading; remembered UI state uses `useUiState` (keys `summary.exposure.search|size|page`).
- No new dependency. Tests: pytest for the endpoint; `bun:test` source-text / pure tests for the front end. New SQL is also valid on PostgreSQL (CLAUDE.md 6.48).
- Production deploy: replace a front-end file only after comparing it with the server copy (they were equal at the last deploy); back up replaced files and `dist` under `D:\Citykart_Applications\backup_pre_<task>`; build on the server; restart only V2.

## Review Focus

1. **Strip counts are real and scoped**: they follow the sidebar's dates, region / cluster / store, and equal the Exceptions / Store Task pages' own counts for the same filter (test against the same engines).
2. **Nothing is lost**: every matrix drill link, the cash statement drill links, the store-wise table's expandable dates and the matched-bills export still exist and work after the restructure.
3. **Narrow screens**: the grid collapses without overlap or clipped figures; the strip wraps.
4. **Empty and loading states**: a period with no exceptions shows "0 stores" (not a skeleton forever); the page frame paints while sections load.
5. **The badge**: abbreviates large counts (6,351 -> 6.3k), disappears at 0, never wraps the pill.

---

### Task UI-1: Alert strip and badge endpoint

**Files:**
- Modify: `app/api_v2_gaps.py` (new route next to `/summary/task-types`), `tests/test_v2_gaps.py`

**Interfaces:**
- Produces: `GET /api/mop/summary/exception-strip` (signed in, period + store / region / cluster filters like the other summary routes, wrapped in `cached_read`) returning `{"cash_short_excess": {"stores": int, "net_shortage": float, "threshold": float}, "bills_pending": {"stores": int, "lines": int, "amount": float}, "others": {"stores": int, "tasks": int, "label": "CMS not done"}, "open_exceptions": int}`.
- Consumes: the engines the Exceptions and Store Task pages use (`queries.exception_counts`-style open-exception counts by type, `store_tasks.type_summary` / `_filtered` for CMS-not-done stores), and the PTC warehouse partitions (`warehouse/ptc/<date>.parquet`, columns `store`, `head`, `amount`).

- [ ] **Step 1: Failing tests** in `tests/test_v2_gaps.py`: `test_exception_strip_counts_distinct_stores_per_category` (fixture: open bill exceptions on two stores, a CMS-not-done task on one store, PTC vouchers with head `Cashier Short/Excess` on one store plus other heads that must not count; assert the three store counts, the voucher count and net), `test_exception_strip_follows_the_store_filter`, `test_open_exceptions_counts_only_open_and_under_investigation`, `test_exception_strip_needs_a_sign_in_and_is_cached`.
- [ ] **Step 2: Run** `python -m pytest tests/test_v2_gaps.py -q -k exception_strip` - FAIL.
- [ ] **Step 3: Implement** the route: bills_pending = distinct stores of open exceptions of the "not received" types (`queries.NOT_RECEIVED_TYPES`) with their line count and amount; others = distinct stores with live CMS-not-done tasks; cash_short_excess = stores whose NET `Cashier Short/Excess` PTC amount over the period (sum of vouchers whose head equals that text exactly, case-sensitive) is a shortage worse than `config.yaml` `exception_strip.cash_short_threshold` (default 5000 rupees; production data: 71 stores at 5,000, 22 at 10,000, 186 at 1,000; counting every store with any such voucher gives 226 of 232 and is meaningless), `net_shortage` = the summed shortage of those stores as a positive rupee figure, `threshold` echoes the setting (read only the three needed columns of the period's partitions; a missing partition folder gives zeros); open_exceptions = count of open + under-investigation exceptions in the period. Same filters as the sibling routes.
- [ ] **Step 4: Run** the tests plus `tests/test_v2_cache.py` - PASS. **Step 5: Commit** `V2: exception strip endpoint (cash short/excess, bills pending, others, open exceptions)`.

### Task UI-2: Card shell, alert strip, Particulars and Store Tasks cards

**Files:**
- Create: `frontend/src/components/screens/DashCard.tsx` (shared card + header), `frontend/src/components/screens/ExceptionStrip.tsx`, `frontend/src/components/screens/StoreTasksCard.tsx`, `frontend/tests/summaryLayout.test.ts`
- Modify: `frontend/src/components/screens/SummaryView.tsx` (grid layout, Particulars card restyle, remove `DashPanels`), `frontend/src/lib/paths.ts` (`exceptionStripPath(filter)`), `frontend/src/lib/prefetch.ts` (add it to the Summary list), `frontend/src/styles.css`

**Interfaces:**
- Produces: `DashCard({ title, icon, tone: "navy" | "teal", action?: ReactNode, pill?: ReactNode, children })`; `ExceptionStrip()` (reads `/summary/exception-strip`); `StoreTasksCard()` (reads `/summary/task-types`; tiles Open Bill / CMS Not Done / High Float: big number = stores, second line = live tasks, value line = amount (rupees via `money`, the float row shows the float amount), "View" -> `/tasks`, "View All" -> `/tasks`); `exceptionStripPath(filter: Filter): string`.
- Consumes: UI-1's endpoint; `/summary/task-types` (`rows[].stores|tasks|amount`).

- [ ] **Step 1: Tests first** (`bun:test`, source-text / pure): `exceptionStripPath` builds `/summary/exception-strip?...` with the filter; `prefetch` Summary list contains it; `SummaryView.tsx` no longer contains `DashPanels`, `Collection health`, `Risk distribution` or `Payment mix`; the three tile labels and the "View Details" label exist; no component under `screens/` imports a symbol that no longer exists.
- [ ] **Step 2-3: Implement** the shared card component and CSS tokens (navy gradient header `--table-header`, teal header for Cash Position, white body, 16 px radius, soft shadow, 2-column grid `.summary-grid` with 1100 px breakpoint), the alert strip (light red gradient, three items with icons, "View Details" -> `/exceptions`), the restyled Particulars card (same table, amber Receivable row, pill "All Amounts in Rs Cr" that follows the unit switch), and the Store Tasks card (tinted tiles: blue / green / orange). Keep every existing drill link in the Particulars table.
- [ ] **Step 4: Verify** with `fe_check.sh` (tests, build, `tsc` clean). **Step 5: Commit** `V2 Summary: card layout, exception strip, Particulars and Store Tasks cards`.

### Task UI-3: Cash Position, Store Exposure, collapsed row, filter bar and tab badge

**Files:**
- Create: `frontend/src/components/screens/CashPositionCard.tsx`, `frontend/src/components/screens/StoreExposureCard.tsx`, `frontend/tests/summaryCards.test.ts`
- Modify: `frontend/src/components/screens/SummaryView.tsx`, `frontend/src/components/screens/SummaryTables.tsx` (move the cash statements into the card; section cards for the three collapsibles), `frontend/src/components/screens/shared.tsx` (`Collapsible` gets `icon` and a `card` look; an open one spans the grid row), `frontend/src/components/Workspace.tsx` (filter row restyle, badge on the Exceptions tab), `frontend/src/styles.css`

**Interfaces:**
- Produces: `CashPositionCard()` (two sub-panels with the existing statement lines and drill links, a green "Closing Balance at Store" bar and an amber "Cash Receivable" bar; cash receivable floored at 0); `StoreExposureCard({ rows })` (search by store code, page size select 10 / 25 / 50 / 100 default 25, "a - b of n" label, previous / next, sortable column headers; remembered with `useUiState` keys `summary.exposure.search|size|page`, page reset on a filter change via `useResetOnChange` with a `seenKey`; cash receivable floored at 0; closing balance tinted green when positive); `formatBadge(n: number): string` (pure: 0 -> "", 999 -> "999", 6351 -> "6.3k", 1_250_000 -> "1.3M").
- Consumes: UI-1's `open_exceptions`; UI-2's `DashCard`; the existing `Collapsible` `stateKey` keys `summary.section.byDate|matched|dataNotes`.

- [ ] **Step 1: Tests first**: `formatBadge` table; `StoreExposureCard` source uses `pickAllowed` for the page size and `useResetOnChange` with a seen key; the cash receivable floor helper (pure) returns 0 for negatives; `Workspace.tsx` renders the badge from `open_exceptions`; the Summary lists the three collapsed sections inside one `.dock` grid.
- [ ] **Step 2-3: Implement** the cards and the dock (three cards in one row; the open one takes the full row below), the filter row cards with icons, the round refresh button and the Cr switch styling (behaviour unchanged), and the tab badge (read `/summary/exception-strip` through the query client so it is cached and prefetched).
- [ ] **Step 4: Verify** with `fe_check.sh`; **Step 5: Commit** `V2 Summary: Cash Position and Store Exposure cards, collapsed section row, restyled filter bar and Exceptions badge`.

### Task UI-4: Deploy and compare

- [ ] Deploy each task as it is approved (hash-compare, backup, in-place replace, server build, V2 restart). After UI-3: compare, for the full period and for one month and one store, the numbers on the new Summary with the figures of the previous deployment (matrix, cash statements, store exposure rows, store task counts): identical to the paisa. Screenshots at 1366 and 1000 px are the operator's check.

---

## Self-review

- **Spec coverage:** mockup items 1-7 map to UI-2 (1-5, strip), UI-3 (2 badge, 3 filter row, 6, 7); the operator's three answers are in the Spec section and in UI-1 / UI-3.
- **Types:** `exceptionStripPath`, `ExceptionStrip`, `StoreTasksCard`, `DashCard`, `CashPositionCard`, `StoreExposureCard`, `formatBadge` are each defined once and used with the same names.
- **Known simplification, stated:** the Store Tasks tile's big number is the store count (199 / 21 / 89 on today's data) with live tasks (1,511 / 64 / 5,314) as the second figure; the mockup's third tile prints a task count under a "Value" caption, which I treat as a drawing slip.
