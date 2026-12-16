"""Phase 1 — the explicit run. CLAUDE.md section 6.14.

Streams each raw source once, normalises it to Parquet, runs R1, and writes
results, exceptions and control totals into SQLite. The dashboard then reads
only what this produced — it never opens a raw file.

No Streamlit imports here: this is callable from a page, a script or a test.
"""

from __future__ import annotations

import gc
import json
import logging
import time
from contextlib import contextmanager
from datetime import date, datetime

import numpy as np
import pandas as pd

from . import ingest as ingest_mod
from . import erp_ingest as erp_ingest_mod
from . import store_sheet_source
from .config import Config
from . import carry_forward
from . import cms_blocks
from . import r1_bill_txn as r1
from . import gateway_agg
from . import lifecycle
from . import master_gaps
from . import store_tasks
from .db import ParkedBillLine, R1BillLine, ReconciliationResult, Run, RunFile
from . import parking
from . import manual_match
from . import masters as masters_mod
from .exceptions import build_r1_exceptions, sync_exceptions
from .r1_chunked import run_r1_chunked

logger = logging.getLogger("mop_reco")

# A `running` row whose heartbeat is older than this is STALLED, never
# trusted as genuinely in-progress (CLAUDE.md 6.14 — this is also what
# queries.STALLED_AFTER_SECONDS must match; the two are kept as separate
# constants only because they live in modules that must not import each
# other, not because they are allowed to disagree).
STALE_RUN_SECONDS = 300


class RunAlreadyInProgress(Exception):
    """Refused to start: another run is already `running`. Found 2026-09-24
    the hard way — a script-triggered run, an operator's own click on the
    Run page, and a THIRD attempt all ended up running at once, each
    holding a five-month dataset in memory, and the machine ran out of RAM
    (one run was OS-OOM-killed outright; another failed to allocate 1.72
    MiB, proof there was nothing left to give). Only one reconciliation may
    be in progress at a time, system-wide, regardless of what triggers it —
    checked HERE, inside `run_reconciliation()` itself, so an ad hoc script
    is refused exactly the same way the Run page's own button is; the lock
    cannot be bypassed by calling this function from somewhere else.

    `stalled=True` means the blocking run's heartbeat is stale (>=5 min) —
    it is not silently overridden even then; the caller (the Run page) must
    show it as STALLED and let the operator explicitly mark it failed
    before a new run's own call to this function will pass the check."""
    def __init__(self, run_id: int, heartbeat_age_seconds, stalled: bool):
        self.run_id = run_id
        self.heartbeat_age_seconds = heartbeat_age_seconds
        self.stalled = stalled
        age_desc = (f"{heartbeat_age_seconds:.0f}s" if heartbeat_age_seconds is not None
                   else "never (no heartbeat recorded)")
        super().__init__(
            f"Run #{run_id} is already in progress (last heartbeat {age_desc} ago)"
            + (" — STALLED, mark it failed before starting a new run" if stalled else "")
        )


def heartbeat(session, run, detail: str = None):
    """Record that the run is still alive, right now, doing `detail` — called
    both at stage boundaries and from INSIDE a long-running loop (the POS
    per-file read, the R1 matching loop), because a stage boundary alone is
    not enough: the incident that forced this (2026-09-24) was ONE stage
    silent for 14+ minutes while genuinely still working. The Run page
    treats a `running` row whose heartbeat_at is more than a couple of
    minutes old as STALLED rather than trusting `status` at face value —
    this is what makes that distinction possible. Commits immediately so a
    concurrent reader (the Run page, mid-run) sees it without waiting for
    the whole run to finish."""
    run.heartbeat_at = datetime.now()
    if detail is not None:
        run.progress_detail = detail
    session.commit()


@contextmanager
def _stage(session, run, timings: dict, name: str):
    """Times one stage of the run so the breakdown is measured, not
    estimated, and marks it as the run's current stage for the duration —
    the Run page's own progress display reads `current_stage` directly."""
    run.current_stage = name
    heartbeat(session, run, detail=None)
    t0 = time.perf_counter()
    try:
        yield
    finally:
        timings[name] = round(time.perf_counter() - t0, 2)
        logger.info(f"stage '{name}': {timings[name]}s")
        try:
            heartbeat(session, run, detail=f"finished '{name}' in {timings[name]}s")
        except Exception as exc:  # noqa: BLE001 - never mask the stage's own error
            # After a failure inside the stage the Session can be unusable (a MemoryError mid-query left it in
            # 'committed' state on run #28). Raising from here would REPLACE the real error and, with it, the
            # failure record. The original exception continues to the run's handler, which rolls back.
            logger.warning(f"stage '{name}': heartbeat not written ({type(exc).__name__}: {str(exc)[:120]})")


def _record_files(session, run_id: int, report):
    for f in report.files:
        session.add(RunFile(
            run_id=run_id,
            source=report.source,
            file_path=f.path,
            file_mtime=f.mtime,
            row_count=report.rows_read,
            note=json.dumps({
                "encoding": f.encoding,
                "business_dates": report.business_dates,
                "control_total": report.control_total,
                "status": report.status,
                "notes": report.notes,
            }, default=str)[:4000],
        ))


def run_reconciliation(config: Config, session, date_from=None, date_to=None,
                       triggered_by: str = None, source_file_paths: dict = None,
                       use_stored_masters: dict = None, window_from=None, allow_sub_period: bool = False) -> dict:
    """Ingest every available source, run R1, persist everything.

    `window_from` (a date, or None for an ordinary full run): a WINDOW run (CLAUDE.md 6.59). Only bills dated on or after it are matched;
    the rows of the earlier dates are carried forward from the latest completed run that covers them, so this run is still a whole-range run
    to every page. The run records whether the sources changed under the carried dates; if they did, the earlier period needs a full run.

    `date_from` / `date_to` filter the RESULT to a business-date range; the
    linkage check in R1 still sees the whole loaded set first, because two
    chargeback-reversals carry dates outside the range they belong to
    (CLAUDE.md 6.3).

    `source_file_paths` (2026-09-24, after a 5-month run took over an hour):
    an optional {source_name: file_path} override for pos_bill_wise/
    axis_edc/bajaj (a single path) and paytm_settlement (a list of zip
    paths, matching `ingest_paytm`'s own `file_paths` argument) — bypasses
    multi-file discovery entirely for that source, reading exactly the
    file(s) named. For a targeted single-month run this also sidesteps a
    real, separate cost: a source folder can hold an old, permanently
    superseded duplicate (e.g. July's retired daily sample sitting beside
    the current monthly export) that discovery would otherwise read in
    full before discarding it in the date/key-overlap resolution — naming
    the file explicitly skips that read altogether. Omit it (or omit a
    key) for the normal, full auto-discovery behaviour.
    """
    source_file_paths = source_file_paths or {}
    use_stored_masters = use_stored_masters or {}

    # The hard lock (2026-09-24) — checked before anything else, including
    # before the new Run row is even created, so a refused attempt leaves
    # no trace in the run history at all. See RunAlreadyInProgress's own
    # docstring for why this exists.
    existing = (session.query(Run).filter(Run.status == "running")
                .order_by(Run.started_at.desc()).first())
    if existing is not None:
        age = ((datetime.now() - existing.heartbeat_at).total_seconds()
               if existing.heartbeat_at else None)
        stalled = age is None or age >= STALE_RUN_SECONDS
        raise RunAlreadyInProgress(existing.id, age, stalled=stalled)

    def _as_date(value):
        if value is None:
            return None
        return value if isinstance(value, date) else date.fromisoformat(str(value))

    d_from, d_to = _as_date(date_from), _as_date(date_to)
    window_from = _as_date(window_from)
    base_run = None
    if window_from is not None:
        if d_from is None or d_to is None:
            raise carry_forward.WindowRunError("A window run needs the whole period's start and end dates.")
        if window_from <= d_from:
            window_from = None            # the window covers the whole range: an ordinary full run
        else:
            base_run = carry_forward.find_base_run(session, d_from, window_from)     # raises, naming what to do, before a Run row exists

    if not allow_sub_period and d_from is not None and d_to is not None:
        carry_forward.check_not_sub_period(session, d_from, d_to)      # CLAUDE.md 6.60: refused before a Run row exists, so it leaves no trace

    started = datetime.now()
    run = Run(
        started_at=started,
        business_dates=json.dumps([str(date_from) if date_from else None,
                                   str(date_to) if date_to else None]),
        status="running",
        triggered_by=triggered_by,
    )
    session.add(run)
    session.commit()
    logger.info(f"run {run.id}: started ({date_from} .. {date_to}) by {triggered_by}")
    run_id_for_failure = run.id          # a plain int: still readable if the Session is damaged later

    load_reports = {}
    timings = {}
    # An operator-authorised use of a STORED master version for this run only (masters.preflight_masters).
    masters_mod.set_stored_masters_in_force(use_stored_masters)

    def _progress(detail: str):
        heartbeat(session, run, detail=detail)

    try:
        # The masters' schema guard (2026-10-13): every master file must still be
        # present with every column the code reads, BEFORE any source is read.
        # A master losing a column used to surface only when the CMS stage first
        # loaded it - after R1 had run - or in the test suite days later.
        with _stage(session, run, timings, "masters_preflight"):
            master_checks = masters_mod.preflight_masters(config, session, use_stored=use_stored_masters)
        master_preflight = masters_mod.preflight_summary(master_checks)
        for check in master_checks:
            for warning in check.warnings:
                logger.warning(f"run {run.id}: master pre-flight: {warning}")

        with _stage(session, run, timings, "ingest_pos_bill_wise"):
            # A window run carries the period before its window, so those POS days are not read again from the ERP (6.62).
            pos_extra = ({"frozen_before": window_from}
                         if window_from is not None and not erp_ingest_mod.pull_earlier_in_window_runs(config) else {})
            bills, bills_report = ingest_mod.ingest_pos_bill_wise(
                config, session, file_path=source_file_paths.get("pos_bill_wise"),
                on_progress=_progress, date_from=date_from, date_to=date_to, **pos_extra)
            load_reports["pos_bill_wise"] = bills_report
            _record_files(session, run.id, bills_report)

        with _stage(session, run, timings, "ingest_paytm"):
            paytm, paytm_report = ingest_mod.ingest_paytm(
                config, session, file_paths=source_file_paths.get("paytm_settlement"))
            load_reports["paytm_settlement"] = paytm_report
            _record_files(session, run.id, paytm_report)

        with _stage(session, run, timings, "ingest_axis_edc"):
            axis, axis_report = ingest_mod.ingest_axis_edc(
                config, session, file_path=source_file_paths.get("axis_edc"))
            load_reports["axis_edc"] = axis_report
            _record_files(session, run.id, axis_report)

        with _stage(session, run, timings, "ingest_bajaj"):
            bajaj, bajaj_report = ingest_mod.ingest_bajaj(
                config, session, file_path=source_file_paths.get("bajaj"))
            load_reports["bajaj"] = bajaj_report
            _record_files(session, run.id, bajaj_report)

        session.commit()

        # R1 reads the warehouse one business date at a time (2026-10-13), so
        # the ingest frames are no longer needed: release them before matching
        # starts. What R1 needs is already on disk - ingest wrote one Parquet
        # per business date per source and named them in its report.
        paytm_wh, axis_wh = dict(paytm_report.warehouse_paths), dict(axis_report.warehouse_paths)
        bill_files = dict(bills_report.warehouse_paths)
        pool_files = {"paytm": dict(paytm_report.warehouse_paths),
                      "axis": dict(axis_report.warehouse_paths),
                      "bajaj": dict(bajaj_report.warehouse_paths) if len(bajaj) else {}}
        undated = {name: rep.rows_without_date for name, rep in
                   (("pos_bill_wise", bills_report), ("paytm_settlement", paytm_report),
                    ("axis_edc", axis_report), ("bajaj", bajaj_report)) if rep.rows_without_date}
        if undated:
            # Never silent: a row with no business date has no per-date Parquet
            # to be matched from.
            logger.warning(f"run {run.id}: rows with NO business date are not matched "
                           f"(no per-date file exists for them): {undated}")
        del bills, paytm, axis, bajaj
        gc.collect()

        # Digital lines whose only possible gateway (Axis) has not delivered yet are PARKED, not opened
        # (CLAUDE.md 6.28): later than the last date Axis has any row for, derived from the loaded data.
        axis_last = max((str(k) for k in axis_wh), default=None)
        parked_parts = []

        persist_secs = 0.0
        mode_secs = 0.0
        unmatched_in_range = []
        dates_in_range = []
        mode_rows = mode_other_count = 0
        mode_other_value = 0.0
        persisted_rows = 0
        persisted_at = datetime.now()
        store_sheet_source.digital_mode_begin(session, run.id)
        session.commit()

        carried_dates: list = []
        window_report = None
        if base_run is not None:
            with _stage(session, run, timings, "carry_forward"):
                copied = carry_forward.copy_earlier_rows(session, base_run.id, run.id, d_from, window_from)
                carried_dates = sorted(d for (d,) in session.query(R1BillLine.business_date).filter(
                    R1BillLine.run_id == run.id, R1BillLine.business_date < window_from.isoformat()).distinct())
                pk_rows = session.query(ParkedBillLine.business_date, ParkedBillLine.store, ParkedBillLine.bill_no,
                                        ParkedBillLine.mop, ParkedBillLine.amount).filter(
                    ParkedBillLine.run_id == run.id, ParkedBillLine.business_date < window_from.isoformat()).all()
                if pk_rows:
                    parked_parts.append(pd.DataFrame(pk_rows, columns=["business_date", "store", "bill_no", "mop", "amount"]))
                window_report = {"window_from": window_from.isoformat(), "base_run": base_run.id,
                                 "carried_dates": len(carried_dates), "copied": copied}
            earlier_bill_files = {d: pth for d, pth in bill_files.items() if d < window_from.isoformat()}
            bill_files = {d: pth for d, pth in bill_files.items() if d >= window_from.isoformat()}
            logger.info(f"run {run.id}: WINDOW run from {window_from} (base run {base_run.id}); "
                        f"{len(carried_dates)} earlier date(s) carried forward, {len(bill_files)} date(s) matched")

        def _on_day(day_str, day_frame):
            """Called by the chunked matcher, oldest date first, with ONE date's
            final lines: persist and commit that date, keep only what the
            run-level stages still need (the unmatched lines), free the rest."""
            nonlocal persist_secs, mode_secs, mode_rows, mode_other_count
            nonlocal mode_other_value, persisted_rows
            bd = date.fromisoformat(day_str)
            if (d_from is not None and bd < d_from) or (d_to is not None and bd > d_to):
                return      # took part in matching, outside the requested range
            t0 = time.perf_counter()
            day_frame, parked = parking.split_parked(day_frame, axis_last, config.raw)
            if len(parked):
                session.execute(ParkedBillLine.__table__.insert(), _parked_records(run.id, parked))
                parked_parts.append(parked[["business_date", "store", "bill_no", "mop", "amount"]])
            persisted_rows += _persist_day(session, run.id, day_str, day_frame, persisted_at)
            t1 = time.perf_counter()
            rows, oc, ov = store_sheet_source.digital_mode_add_day(session, run.id, day_frame)
            mode_rows += rows
            mode_other_count += oc
            mode_other_value += ov
            session.commit()      # durable and visible on Summary the moment this returns
            t2 = time.perf_counter()
            persist_secs += t1 - t0
            mode_secs += t2 - t1
            unmatched_in_range.append(day_frame.loc[~day_frame["matched"]])
            dates_in_range.append(day_str)

        with _stage(session, run, timings, "r1_match"):
            result = run_r1_chunked(
                bill_files, pool_files, on_day=_on_day, on_progress=_progress,
                carried=(carry_forward.carried_lines(session, base_run.id, d_from, window_from)
                         if base_run is not None else None))
        # Persistence happens inside the matcher's per-date loop; report it as
        # its own stage so the stage table stays comparable with earlier runs.
        timings["r1_match"] = round(timings["r1_match"] - persist_secs - mode_secs, 2)
        timings["persist_results"] = round(persist_secs, 2)
        timings["persist_digital_mode_agg"] = round(mode_secs, 2)

        if mode_other_count:
            logger.warning(
                f"run {run.id}: {mode_other_count} matched digital bill line(s) worth "
                f"{mode_other_value:,.2f} carried a gateway/payment_mode combination "
                "this app does not recognise and were folded into Unclassified, "
                "never guessed into Card or UPI - see docs/MOP_PAYMENT_MODE.md")
        digital_mode_report = {"rows": mode_rows, "other_matched_count": mode_other_count,
                               "other_matched_value": round(mode_other_value, 2)}
        logger.info(f"run {run.id}: persisted {len(dates_in_range)} date(s), "
                    f"{persisted_rows} R1 bill-line detail rows, committed per date")

        with _stage(session, run, timings, "persist_txn_day_agg"):
            txn_agg_rows = _persist_txn_day_agg(session, run.id, result.txn_agg)

        if base_run is not None:
            with _stage(session, run, timings, "check_earlier_period"):
                ta = result.txn_agg
                pool_totals = ([] if ta is None or len(ta) == 0 else
                               list(zip(ta["business_date"].astype(str), ta["store"], ta["gateway"], ta["total_n"], ta["total_v"])))
                window_report["earlier_period"] = carry_forward.check_earlier_period(
                    session, base_run.id, run.id, window_from, d_from, earlier_bill_files, pool_totals, r1.DIGITAL_CLASSES)
                window_report["carried_marked"] = result.carried_marked
            changed = window_report["earlier_period"]["changed_dates"]
            if changed:
                logger.warning(f"run {run.id}: the sources changed under {len(changed)} carried-forward date(s) "
                               f"({changed[:5]}...) - the earlier period needs a FULL run")

        bill_lines = (pd.concat(unmatched_in_range, ignore_index=True)
                      if unmatched_in_range else pd.DataFrame({"matched": pd.Series(dtype=bool)}))
        has_lines = bool(dates_in_range or carried_dates)

        # Every date in the REQUESTED range that produced zero bills is
        # named explicitly (2026-09-24) - "nothing there" and "not loaded"
        # look identical otherwise, which is exactly the confusion that
        # led to a whole diagnostic round-trip over April-August showing
        # zero. A gap here is not necessarily wrong (a store network can
        # genuinely have no digital bills some day), but it must never be
        # silent.
        dates_with_bills = set(dates_in_range) | set(carried_dates)
        no_data_dates = []
        if date_from is not None and date_to is not None:
            no_data_dates = sorted(
                d.isoformat() for d in pd.date_range(date_from, date_to).date
                if d.isoformat() not in dates_with_bills)
            if no_data_dates:
                logger.warning(
                    f"run {run.id}: {len(no_data_dates)} date(s) in the requested "
                    f"range produced ZERO digital bill lines - not an error by "
                    f"itself, but reported rather than silently absorbed: "
                    f"{no_data_dates[:10]}{'...' if len(no_data_dates) > 10 else ''}")

        # The store-day / date-total aggregates (CLAUDE.md's performance
        # rework, 2026-09-20): computed once here, for the run's own full
        # range, so Summary reads an indexed lookup instead of rebuilding
        # the whole cash-book sheet from PTC/CMS/opening-balance/POS on
        # every page load. Resolved to concrete dates from the bill lines
        # themselves when the run itself carried no explicit range (rule 8
        # - never a hardcoded fallback date).
        with _stage(session, run, timings, "persist_store_day_agg"):
            if has_lines:
                agg_from = d_from or date.fromisoformat(min(dates_in_range))
                agg_to = d_to or date.fromisoformat(max(dates_in_range))
                agg_report = store_sheet_source.persist_aggregates(
                    session, run.id, agg_from, agg_to)
            else:
                agg_report = {"store_days": 0, "dates": 0, "elapsed": 0.0}

        # The MOP-bucket sale aggregate (2026-09-18, the Summary particulars
        # matrix) — a separate stage from persist_store_day_agg above since
        # it reads pos_bill_wise on its own bucket taxonomy (card/upi/cash/
        # gift_voucher/credit_note_issued/credit_note_received), not the E
        # column's plain cash-only split. Same range as the store-day agg,
        # so the two can never disagree about what period they cover.
        with _stage(session, run, timings, "persist_mop_day_agg"):
            if has_lines:
                mop_agg_report = store_sheet_source.persist_mop_day_agg(
                    session, run.id, agg_from, agg_to)
            else:
                mop_agg_report = {"rows": 0, "elapsed": 0.0}

        # The gateway MDR totals (2026-12-03): what each gateway settled, with its MDR and GST, per date x store x gateway x channel x mode - so the
        # V2 "MDR by store" drill-down reads a table instead of grouping ~6 M gateway-file rows per click. After persist_mop_day_agg because Bajaj's
        # UPI / card split comes from the matched bill lines saved above; same range as the aggregates above. Not fatal: a run without the rows
        # keeps the live path (the table is derived; it is rebuilt by scripts/backfill_gateway_day_agg.py).
        with _stage(session, run, timings, "persist_gateway_day_agg"):
            if has_lines:
                try:
                    gateway_agg_report = {"rows": gateway_agg.persist(session, run.id, agg_from, agg_to),
                                          "date_from": agg_from.isoformat(), "date_to": agg_to.isoformat()}
                except Exception as exc:  # noqa: BLE001 - derived data; never fail the run for it
                    session.rollback()
                    logger.warning(f"run {run.id}: gateway_day_agg not written ({type(exc).__name__}: {str(exc)[:200]})")
                    gateway_agg_report = {"rows": 0, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            else:
                gateway_agg_report = {"rows": 0}

        # The Card/UPI aggregate (2026-09-19, docs/MOP_PAYMENT_MODE.md) is
        # written date by date inside the matcher's loop above - payment_mode
        # only exists after matching, so it cannot be rebuilt later from raw POS.

        # Gateway rows dated OUTSIDE the requested range (a September file carries 1 October rows) took part in
        # matching - a late bill can match one by reference - but they are not the period's transactions: with no
        # bills loaded for their date they would all read "unmapped". They are kept out of the exception register
        # and counted here, by gateway, with their value (2026-10-17).
        outside_range = {"rows": 0, "value": 0.0, "by_gateway": {}, "dates": []}
        um = result.unmapped_txns
        if len(um) and (d_from is not None or d_to is not None):
            days = pd.to_datetime(um["business_date"]).dt.date
            inside = pd.Series(True, index=um.index)
            if d_from is not None:
                inside &= days >= d_from
            if d_to is not None:
                inside &= days <= d_to
            out_df = um.loc[~inside]
            if len(out_df):
                outside_range = {
                    "rows": int(len(out_df)), "value": round(float(pd.to_numeric(out_df["amount"]).sum()), 2),
                    "by_gateway": {g: {"rows": int(n), "value": round(float(v), 2)} for g, (n, v) in
                                   out_df.groupby("gateway")["amount"].agg(["size", "sum"]).iterrows()},
                    "dates": [str(out_df["business_date"].min()), str(out_df["business_date"].max())]}
                result.unmapped_txns = um.loc[inside]
                logger.info(f"run {run.id}: {outside_range['rows']} unmapped gateway row(s) dated outside "
                            f"{d_from}..{d_to} kept for matching but not registered as exceptions")

        with _stage(session, run, timings, "exception_register"):
            exceptions = build_r1_exceptions(bill_lines, result)
            sync_result = sync_exceptions(
                session, run.id, exceptions,
                protect_bills_before=window_from.isoformat() if window_from is not None else None)

        # The manual overlay is re-checked against the fresh run, never
        # discarded by it (rule 2). Three outcomes, all reported: redundant
        # (the engine now matches the same way), CONFLICTED (it matches a
        # different transaction — both kept, a person resolves), or orphaned
        # (the bill has left the dump). See manual_match.reconcile_after_run.
        with _stage(session, run, timings, "manual_overlay"):
            overlay = manual_match.reconcile_after_run(session, run.id)
            manual_result = {
                "superseded": [m.id for m in overlay.superseded],
                "conflicted": [m.id for m in overlay.conflicted],
                "orphaned": [m.id for m in overlay.orphaned],
                "unchanged": overlay.unchanged,
            }
        if overlay.conflicted:
            logger.warning(
                f"run {run.id}: {len(overlay.conflicted)} manual match(es) now "
                "CONFLICT with the engine — neither was overwritten, both are "
                "on the Manual matches page for a person to resolve"
            )

        # A transaction a person matched or refunded stays CLOSED in the exception register across a
        # re-run (a new run rebuilds the register, and must never re-list what a person resolved).
        # Idempotent; a failure is logged, never fatal.
        with _stage(session, run, timings, "sync_closures"):
            try:
                lifecycle.sync_closures(session)
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                logger.error(f"run {run.id}: closure sync failed: {exc}", exc_info=True)

        # Store tasks (2026-10-14): create the new, revise the live, auto-close the ones whose
        # condition has cleared. Derived from this run's own rows and never alters a bill, a
        # match or a balance - so a failure here must not fail the reconciliation, but it is
        # recorded on the run and logged as an error, never swallowed.
        store_task_report = {}
        with _stage(session, run, timings, "store_tasks"):
            try:
                store_task_report = store_tasks.sync_tasks(
                    session, run.id, date.today(), config.raw).as_dict()
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                logger.error(f"run {run.id}: store task sync failed: {exc}", exc_info=True)
                store_task_report = {"error": f"{type(exc).__name__}: {exc}"}

        # CMS Reco inputs (2026-10-16): the Axis CMS slips and PTC deposits the CMS Reco page reads.
        # Never alters a bill or a balance; a failure is recorded on the run, not swallowed, and does
        # not fail the reconciliation (the pickup-location master file can be broken independently).
        cms_report = {}
        with _stage(session, run, timings, "cms_slips"):
            try:
                cms_report = cms_blocks.persist(session, run.id, config)
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                logger.error(f"run {run.id}: CMS slips persist failed: {exc}", exc_info=True)
                cms_report = {"error": f"{type(exc).__name__}: {exc}"}

        # The standing list of identifiers no master resolves (master_gaps.py) - from the data just read.
        gaps_report = {}
        with _stage(session, run, timings, "master_gaps"):
            try:
                gaps_report = master_gaps.persist(
                    session, run.id, str(d_from or min(dates_in_range)), str(d_to or max(dates_in_range)),
                    paytm_wh, axis_wh) if dates_in_range else {}
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                logger.error(f"run {run.id}: master gaps failed: {exc}", exc_info=True)
                gaps_report = {"error": f"{type(exc).__name__}: {exc}"}

        parked_report = {"gateway": "axis", "last_date_with_data": axis_last, "lines": 0, "bills": 0, "value": 0.0,
                         "by_month": {}, "by_mop": {}}
        if parked_parts:
            pk = pd.concat(parked_parts, ignore_index=True)
            pk["amount"] = pd.to_numeric(pk["amount"])
            parked_report.update(
                lines=int(len(pk)), bills=int(pk["bill_no"].nunique()), value=round(float(pk["amount"].sum()), 2),
                by_month={m: {"lines": int(len(g)), "value": round(float(g["amount"].sum()), 2)}
                          for m, g in pk.groupby(pk["business_date"].astype(str).str[:7])},
                by_mop={m: {"lines": int(len(g)), "value": round(float(g["amount"].sum()), 2)}
                        for m, g in pk.groupby("mop")},
                dates=[str(pk["business_date"].min()), str(pk["business_date"].max())])
            logger.warning(f"run {run.id}: {parked_report['lines']} digital line(s) worth {parked_report['value']:,.2f} "
                           f"are PARKED awaiting Axis (no Axis file after {axis_last}) - not exceptions")

        missing_input = {}
        if dates_in_range:
            last_day = d_to or date.fromisoformat(max(dates_in_range))
            cms_missing = sorted(d.isoformat() for d in store_tasks.cms_absent_dates(last_day))
            if cms_missing:
                missing_input["cms"] = cms_missing
                logger.warning(f"run {run.id}: CMS holds no data on {cms_missing} - treated as absent input, "
                               "not as zero-deposit days; no 'CMS not done' task is raised on them")
            if axis_last and axis_last < max(dates_in_range):
                missing_input["axis"] = {"no_data_after": axis_last, "through": max(dates_in_range)}

        r1_summary = dict(result.summary)
        if base_run is not None:
            r1_summary.update(carry_forward.whole_range_r1_summary(session, run.id))     # the line figures cover the carried dates too
        run.finished_at = datetime.now()
        run.status = "completed"
        run.notes = json.dumps({
            "window": window_report,
            "missing_input": missing_input,
            "source_completeness": (bills_report.breakdown or {}).get("completeness"),
            "awaiting_source": parked_report,
            "r1": r1_summary,
            "unmapped_outside_range": outside_range,
            "master_gaps": gaps_report,
            "cms_slips": cms_report,
            "store_tasks": store_task_report,
            "exceptions": sync_result,
            "manual_overlay": manual_result,
            "store_day_agg": agg_report,
            "mop_day_agg": mop_agg_report,
            "gateway_day_agg": gateway_agg_report,
            "digital_mode_agg": digital_mode_report,
            "timings": timings,
            "masters_preflight": master_preflight,
            "load": {k: {"rows_read": v.rows_read, "status": v.status,
                         "control_total": v.control_total, "notes": v.notes}
                    for k, v in load_reports.items()},
            "no_data_dates": no_data_dates,
        }, default=str)
        session.commit()

        elapsed = (run.finished_at - started).total_seconds()
        logger.info(f"run {run.id}: completed in {elapsed:.1f}s — {result.summary}")

        return {
            "run_id": run.id,
            "elapsed_seconds": elapsed,
            "r1": r1_summary,
            "exceptions": sync_result,
            "manual_overlay": manual_result,
            "timings": timings,
            "load_reports": load_reports,
            "no_data_dates": no_data_dates,
        }

    except Exception as exc:
        # Found 2026-09-24, the hard way: a DB-level failure (e.g. the
        # exception_register IntegrityError below) leaves the Session in a
        # "pending rollback" state — SQLAlchemy refuses ANY further use,
        # including this handler's own attempt to set run.status="failed"
        # and commit, until `rollback()` is called first. Without this, the
        # handler's own commit raised a SECOND exception (PendingRollbackError)
        # that masked the first and crashed the process with the run still
        # sitting at status="running" forever — precisely the "stuck, not
        # marked failed" failure mode this handler exists to prevent.
        # `rollback()` discards only this stage's own uncommitted work; every
        # EARLIER stage's per-date commits (ingestion, R1 matching's
        # persist_results) are already durable and are untouched by it.
        failed_stage = next(reversed(timings), None) or "unknown"
        try:
            session.rollback()
            failed_stage = run.current_stage or failed_stage
            run.finished_at = datetime.now()
            run.status = "failed"
        except Exception:  # noqa: BLE001 - the Session is unusable: record the failure through a fresh one
            bind = session.get_bind()
            session.close()
            from .db import get_session as _get_session
            session = _get_session(bind)
            run = session.get(Run, run_id_for_failure)
            run.finished_at = datetime.now()
            run.status = "failed"
        # JSON, like every other successful-path write to `notes` — a plain
        # string here (as this used to be) breaks every reader that assumes
        # `notes` is JSON, including run_history() on the Run page itself,
        # the exact page an operator opens to see WHY a run failed.
        run.notes = json.dumps({
            "failure_reason": f"{type(exc).__name__}: {exc}",
            "timings": timings,
            "current_stage": failed_stage,
        })
        session.commit()
        logger.error(f"run {run.id}: FAILED at stage '{failed_stage}' — {type(exc).__name__}: {exc}")
        raise

    finally:
        masters_mod.clear_stored_masters_in_force()      # authorised for ONE run only


def _s(v):
    return None if pd.isna(v) else str(v)


def _bill_line_record(run_id: int, row) -> dict:
    return {
        "run_id": run_id,
        "business_date": str(row.business_date),
        "store": _s(row.store),
        "bill_no": _s(row.bill_no),
        "line_seq": int(getattr(row, "line_seq", 1) or 1),
        "mop": _s(row.mop),
        "mop_class": _s(row.mop_class),
        "amount": float(row.amount),
        "paytm_ref": _s(row.paytm_ref),
        "axis_ref": _s(row.axis_ref),
        "bajaj_ref": _s(row.bajaj_ref),
        "matched": bool(row.matched),
        "match_tier": _s(row.match_tier),
        "matched_gateway": _s(row.matched_gateway),
        "matched_txn_ref": _s(row.matched_txn_ref),
        "payment_mode": _s(getattr(row, "matched_payment_mode", None)),
        "status": _s(row.status),
        "date_diff_days": int(getattr(row, "date_diff_days", 0) or 0),
        "match_note": _s(getattr(row, "match_note", None)),
        # BILL_TIME / CREATEBY (2026-09-29) — carried from the POS ingest
        # straight through matching, unchanged; real columns, not a JSON
        # detail blob. Null on the rare row a source file predates these
        # two columns for.
        "bill_time": _s(getattr(row, "bill_time", None)),
        "created_by": _s(getattr(row, "created_by", None)),
    }


def _persist_txn_day_agg(session, run_id: int, txn_agg) -> int:
    """The engine's per-(date, store, gateway) transaction totals, written once for the run (see
    db.TxnDayAgg for why the Summary reads this instead of the gateway pool). Replaced, never
    appended, so replaying a run id cannot leave duplicates."""
    from .db import TxnDayAgg

    session.query(TxnDayAgg).filter(TxnDayAgg.run_id == run_id).delete()
    if txn_agg is None or len(txn_agg) == 0:
        session.commit()
        return 0
    records = [{
        "run_id": run_id, "business_date": str(r.business_date),
        "store": None if pd.isna(r.store) else str(r.store), "gateway": str(r.gateway),
        "total_n": int(r.total_n), "total_v": float(r.total_v),
        "mapped_n": int(r.mapped_n), "mapped_v": float(r.mapped_v),
        "pool_n": int(r.pool_n), "pool_v": float(r.pool_v),
        "consumed_n": int(r.consumed_n), "consumed_v": float(r.consumed_v),
    } for r in txn_agg.itertuples(index=False)]
    for i in range(0, len(records), 5000):
        session.execute(TxnDayAgg.__table__.insert(), records[i:i + 5000])
    session.commit()
    return len(records)


def _text_column(series: pd.Series) -> pd.Series:
    """`_s()` over a whole column: None for a missing value, str(value)
    otherwise - without a Python call per cell when the column is already text."""
    if pd.api.types.is_string_dtype(series.dtype) and not pd.api.types.is_object_dtype(series.dtype):
        return series.astype(object).where(series.notna(), None)
    return series.map(_s).astype(object)


def _bill_line_records(run_id: int, day: pd.DataFrame) -> list:
    """The list `[_bill_line_record(run_id, row) for row in day.itertuples()]`,
    built column-wise. `tests/test_runs_persist.py` asserts the two are
    identical row for row; `_bill_line_record` stays as the specification."""
    n = len(day)

    def col(name, default=None):
        return day[name] if name in day.columns else pd.Series([default] * n, index=day.index)

    line_seq = pd.to_numeric(col("line_seq", 1), errors="coerce").fillna(1)
    line_seq = line_seq.where(line_seq != 0, 1).astype("int64")
    diff = pd.to_numeric(col("date_diff_days", 0), errors="coerce").fillna(0).astype("int64")
    out = pd.DataFrame({
        "run_id": run_id,
        "business_date": day["business_date"].map(str),
        "store": _text_column(day["store"]),
        "bill_no": _text_column(day["bill_no"]),
        "line_seq": line_seq,
        "mop": _text_column(day["mop"]),
        "mop_class": _text_column(day["mop_class"]),
        "amount": day["amount"].astype("float64"),
        "paytm_ref": _text_column(day["paytm_ref"]),
        "axis_ref": _text_column(day["axis_ref"]),
        "bajaj_ref": _text_column(day["bajaj_ref"]),
        "matched": day["matched"].astype(bool),
        "match_tier": _text_column(day["match_tier"]),
        "matched_gateway": _text_column(day["matched_gateway"]),
        "matched_txn_ref": _text_column(day["matched_txn_ref"]),
        "payment_mode": _text_column(col("matched_payment_mode")),
        "status": _text_column(day["status"]),
        "date_diff_days": diff,
        "match_note": _text_column(col("match_note")),
        "bill_time": _text_column(col("bill_time")),
        "created_by": _text_column(col("created_by")),
    })
    # Column by column, straight to Python scalars: `DataFrame.to_dict("records")`
    # over an all-object frame was ~30% of a day's persistence.
    cols = list(out.columns)
    lists = []
    for c in cols:
        column = out[c]
        if column.isna().any():
            column = column.astype(object).where(column.notna(), None)
        lists.append(column.tolist())
    return [dict(zip(cols, row)) for row in zip(*lists)]


def _store_payloads(day: pd.DataFrame):
    """[(store, payload dict)] for one date, oldest-key-first exactly like
    `day.groupby("store", dropna=False)`: the per-store counts and sums the
    reconciliation_results rows carry. Each store's amounts are summed with the
    same numpy routine `Series.sum` uses (np.nansum over that store's own
    contiguous values), so every figure is bit-identical to the per-group loop
    this replaces (`tests/test_runs_persist.py` holds that loop as the spec)."""
    amount = day["amount"].to_numpy(dtype="float64")
    matched = day["matched"].to_numpy(dtype=bool)
    tier = day["match_tier"]
    is_t1 = (tier == "Tier 1").fillna(False).to_numpy(dtype=bool)
    is_t2 = (tier == "Matched (EDC OTHER)").fillna(False).to_numpy(dtype=bool)
    is_amb = (tier == "Ambiguous").fillna(False).to_numpy(dtype=bool)
    groups = day.groupby("store", dropna=False).indices
    out = []
    for store in sorted(groups, key=lambda k: (pd.isna(k), "" if pd.isna(k) else k)):
        idx = groups[store]
        a, m = amount[idx], matched[idx]
        out.append((store, {
            "digital_bill_lines": int(len(idx)),
            "matched": int(m.sum()),
            "unmatched": int((~m).sum()),
            "tier1": int(is_t1[idx].sum()),
            "tier2": int(is_t2[idx].sum()),
            "ambiguous": int(is_amb[idx].sum()),
            "digital_value": float(np.nansum(a)),
            "matched_value": float(np.nansum(a[m])),
            "unmatched_value": float(np.nansum(a[~m])),
        }))
    return out


def _parked_records(run_id: int, parked: pd.DataFrame) -> list:
    out = []
    for r in parked.itertuples(index=False):
        out.append({
            "run_id": run_id, "business_date": str(r.business_date), "store": _s(r.store), "bill_no": _s(r.bill_no),
            "line_seq": None if pd.isna(getattr(r, "line_seq", None)) else int(r.line_seq), "mop": _s(r.mop),
            "amount": float(r.amount), "axis_ref": _s(getattr(r, "axis_ref", None)), "awaiting_source": "axis",
            "reason": "only an Axis gateway row could settle it and no Axis file covers this date"})
    return out


def _persist_day(session, run_id: int, business_date, day: pd.DataFrame, now) -> int:
    """One business date: its per-store result rows and its bill-line detail.
    Added to the session only - the caller commits (once per date)."""
    for store, payload in _store_payloads(day):
        session.add(ReconciliationResult(
            run_id=run_id, reconciliation="R1",
            business_date=str(business_date), store=str(store),
            payload=json.dumps(payload), created_at=now,
        ))
    records = _bill_line_records(run_id, day)
    if records:
        # Core executemany: ~30% cheaper than the ORM's bulk_insert_mappings for the
        # same rows (the detail table is the largest thing a run writes).
        session.execute(R1BillLine.__table__.insert(), records)
    return len(records)


def _persist_r1(session, run_id: int, bill_lines: pd.DataFrame, result, on_progress=None):
    """One results row per store x business_date, plus the per-line detail the
    transaction view pages through — committed ONE BUSINESS DATE AT A TIME
    (2026-09-24), not once for the whole range.

    Kept for callers that already hold a whole range of matched lines; the
    run itself now persists each date as the chunked matcher yields it
    (`run_reconciliation`, 2026-10-13) through the same `_persist_day`."""
    now = datetime.now()
    dates = sorted(bill_lines["business_date"].dropna().unique())
    total_rows_written = 0

    for i, business_date in enumerate(dates, 1):
        day = bill_lines[bill_lines["business_date"] == business_date]
        total_rows_written += _persist_day(session, run_id, business_date, day, now)
        # Committed HERE, per date: durable and visible to any other reader
        # the instant this returns; a crash on the NEXT date loses only it.
        session.commit()
        if on_progress:
            on_progress(f"persisted {i:,} of {len(dates):,} dates "
                       f"({business_date}, {total_rows_written:,} rows so far)")

    logger.info(f"run {run_id}: persisted {len(dates)} date(s), "
               f"{total_rows_written} R1 bill-line detail rows, committed per date")
