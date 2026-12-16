"""Window runs: reconcile the last N days, carry the earlier period forward (CLAUDE.md 6.59).

A routine run re-matches only the recent window. The R1 rows of the earlier dates are COPIED from the latest completed run (the
"base run") into the new run, so the new run is still a whole-range run: every page, every aggregate and every register reads it
exactly as it reads a full run. What the window run does NOT do is re-read the earlier months through the matcher - and it checks,
cheaply, whether the sources changed under them (`check_earlier_period`); if they did, the run says so and a full run is needed.

Pure database functions - no Streamlit, no file reads except the per-date POS partitions named by the caller.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta

import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq
from sqlalchemy import func, insert, literal, select

from .db import DigitalModeAgg, ParkedBillLine, R1BillLine, ReconciliationResult, Run

logger = logging.getLogger("mop_reco")

COPIED_TABLES = (R1BillLine, ReconciliationResult, ParkedBillLine, DigitalModeAgg)


class WindowRunError(ValueError):
    """The window run cannot be made safely; the message says what to do instead (run the full period)."""


def window_start(date_from: date, date_to: date, window_days: int) -> date | None:
    """First date of the window, or None when the window would cover the whole range (a full run)."""
    if not window_days or window_days <= 0:
        return None
    start = date_to - timedelta(days=window_days - 1)
    return start if start > date_from else None


def _run_range(run: Run):
    try:
        raw = json.loads(run.business_dates or "[]")
    except (TypeError, ValueError):
        return None, None
    if not isinstance(raw, list) or not raw:
        return None, None
    lo = date.fromisoformat(str(raw[0])) if raw[0] else None
    hi = date.fromisoformat(str(raw[-1])) if raw[-1] else None
    return lo, hi


class SubPeriodRunError(WindowRunError):
    """The run would cover less than the latest completed run, so every page would show only that slice (CLAUDE.md 6.60)."""


def latest_completed_range(session):
    """(run, lo, hi) of the latest COMPLETED run, or None when there is none. A held ("partial") or failed run never counts."""
    run = session.query(Run).filter(Run.status == "completed").order_by(Run.id.desc()).first()
    if run is None:
        return None
    lo, hi = _run_range(run)
    return (run, lo, hi) if lo is not None and hi is not None else None


def check_not_sub_period(session, date_from: date, date_to: date) -> None:
    """Refuse a run whose range does not cover the latest completed run's range: the pages follow the latest completed run, so such a run
    would make every date outside it read as "not reconciled" and the register would auto-resolve what lies outside it (runs 12, 14 and
    17: 6,337 exceptions auto-resolved, 463 manual matches orphaned). A part-period run (plan_part_period) is the way to re-run only
    the recent part: the earlier period is carried forward and the run still covers the whole period."""
    latest = latest_completed_range(session)
    if latest is None:
        return
    run, lo, hi = latest
    if date_from > lo or date_to < hi:
        raise SubPeriodRunError(
            f"Run #{run.id} covers {lo} to {hi}. A run for {date_from} to {date_to} would leave every page showing only that part. "
            f"Choose 'Part period' to re-run only {date_from} onward and keep {lo} to {date_from - timedelta(days=1)} as it is, "
            f"or run the whole period {lo} to {max(hi, date_to)}.")


def plan_part_period(session, part_from: date, part_to: date) -> dict:
    """A PART-PERIOD run: re-match `part_from`..`part_to`, keep everything before `part_from` exactly as the last good run left it.

    The earlier period is the latest completed run's own range up to the day before `part_from` (it is carried forward by the window
    machinery, so the new run is still a whole-period run to every page). `part_to` must reach the end of what that run holds, otherwise
    the dates after it would drop out of the new run. Returns {full: True, ...} when nothing earlier exists (an ordinary run)."""
    if part_to < part_from:
        raise WindowRunError("The end date is before the start date.")
    saw_earlier = False
    for run in session.query(Run).filter(Run.status == "completed").order_by(Run.id.desc()):
        lo, hi = _run_range(run)
        if lo is None or hi is None or lo >= part_from:
            continue
        saw_earlier = True
        if hi < part_from - timedelta(days=1):
            continue                      # this run stops before the part starts: it cannot carry the days in between
        if part_to < hi:
            raise WindowRunError(
                f"Run #{run.id} holds results up to {hi}, but this part ends on {part_to}: the dates after it would drop out. "
                f"Set the end date to {hi} or later, or run the whole period.")
        return {"full": False, "date_from": lo, "window_from": part_from, "date_to": part_to, "base_run": run.id, "base_to": hi,
                "carried_days": (part_from - lo).days, "matched_days": (part_to - part_from).days + 1}
    if saw_earlier:
        raise WindowRunError(f"No completed run reaches {part_from - timedelta(days=1)}, so the days before {part_from} cannot be carried forward. Run the whole period.")
    return {"full": True, "date_from": part_from, "window_from": None, "date_to": part_to, "base_run": None,
            "note": "Nothing earlier has been reconciled, so this is an ordinary run."}


def find_base_run(session, date_from: date, window_from: date, exclude_run_id: int = None) -> Run:
    """The latest COMPLETED run whose range covers [date_from, window_from - 1]. A held ("partial") or failed run is never a base.
    Raises WindowRunError naming the reason when there is none."""
    need_to = window_from - timedelta(days=1)
    q = session.query(Run).filter(Run.status == "completed")
    if exclude_run_id is not None:
        q = q.filter(Run.id != exclude_run_id)
    for run in q.order_by(Run.id.desc()):
        lo, hi = _run_range(run)
        if lo is not None and hi is not None and lo <= date_from and hi >= need_to:
            return run
    raise WindowRunError(
        f"No completed run covers {date_from} to {need_to}, so the earlier period cannot be carried forward. "
        "Run the full period.")


def copy_earlier_rows(session, base_run_id: int, new_run_id: int, date_from: date, window_from: date) -> dict:
    """INSERT ... SELECT the base run's rows dated [date_from, window_from) into the new run. Returns rows copied per table."""
    lo, hi = date_from.isoformat(), window_from.isoformat()
    out = {}
    for model in COPIED_TABLES:
        table = model.__table__
        cols = [c.name for c in table.columns if c.name not in ("id", "run_id")]
        sel = select(literal(new_run_id).label("run_id"), *[table.c[c] for c in cols]).where(
            table.c.run_id == base_run_id, table.c.business_date >= lo, table.c.business_date < hi)
        session.execute(insert(table).from_select(["run_id", *cols], sel))
        session.commit()
        # rowcount of INSERT..SELECT is -1 on PostgreSQL: count what landed instead
        out[table.name] = int(session.execute(select(func.count()).select_from(table).where(
            table.c.run_id == new_run_id, table.c.business_date >= lo, table.c.business_date < hi)).scalar() or 0)
    return out


def carried_lines(session, base_run_id: int, date_from: date, window_from: date, batch: int = 50_000):
    """(gateway, reference, amount, date, store) for every MATCHED line of the base run dated [date_from, window_from) - what
    `r1_chunked.run_r1_chunked(carried=...)` marks as already held. A Tier 1 line carries no date or store (it took the first unused row of its
    key); a Tier 2 (EDC OTHER) line carries its bill's date and store."""
    t = R1BillLine.__table__
    stmt = (select(t.c.match_tier, t.c.matched_gateway, t.c.matched_txn_ref, t.c.amount, t.c.business_date, t.c.store)
            .where(t.c.run_id == base_run_id, t.c.matched.is_(True),
                   t.c.business_date >= date_from.isoformat(), t.c.business_date < window_from.isoformat())
            .execution_options(yield_per=batch))
    for tier, gateway, ref, amount, day, store in session.execute(stmt):
        if gateway is None or amount is None:
            continue
        if tier == "Tier 1":
            yield (gateway, ref, float(amount), None, None)
        else:
            yield (gateway, ref, float(amount), day, store)


def whole_range_r1_summary(session, run_id: int) -> dict:
    """The line-level R1 figures over the WHOLE run (carried + window), in the shape `ChunkedResult.summary` reports them."""
    t = R1BillLine.__table__
    rows = session.execute(
        select(t.c.matched, t.c.match_tier, func.count(), func.coalesce(func.sum(t.c.amount), 0))
        .where(t.c.run_id == run_id).group_by(t.c.matched, t.c.match_tier)).all()
    s = dict(digital_bill_lines=0, tier1_matched=0, tier2_matched=0, ambiguous=0, open_exceptions=0, matched_total=0,
             matched_value=0.0, unmatched_value=0.0)
    for matched, tier, n, value in rows:
        n, value = int(n), float(value or 0)
        s["digital_bill_lines"] += n
        if matched:
            s["matched_total"] += n
            s["matched_value"] += value
            if tier == "Tier 1":
                s["tier1_matched"] += n
            elif tier == "Matched (EDC OTHER)":
                s["tier2_matched"] += n
        else:
            s["unmatched_value"] += value
            if tier == "Ambiguous":
                s["ambiguous"] += n
            else:
                s["open_exceptions"] += n
    return s


def _pos_digital_by_date(bill_files: dict, before: str, digital_classes) -> dict:
    out = {}
    import pyarrow as pa
    for d, path in sorted(bill_files.items()):
        if d >= before:
            continue
        t = pq.read_table(path, columns=["mop_class", "in_sale_universe", "amount"])
        ok = pc.and_(t["in_sale_universe"], pc.is_in(t["mop_class"], value_set=pa.array(list(digital_classes))))
        sub = t.filter(ok)
        out[d] = (int(sub.num_rows), round(float(pc.sum(sub["amount"]).as_py() or 0.0), 2))
    return out


def check_earlier_period(session, base_run_id: int, new_run_id: int, window_from: date, date_from: date,
                         bill_files: dict, pool_totals: list, digital_classes) -> dict:
    """Did the SOURCES change under the carried-forward dates? Cheap, no matching:
    * POS: digital bill-line count and amount per earlier date, from the warehouse partition, against the carried r1 rows plus parked lines;
    * gateways: transactions per earlier date and gateway (`pool_totals` = (date, store, gateway, n, value) over every row the files hold),
      against the base run's `txn_day_agg`.
    Returns {"changed_dates": [...], "pos": [...], "gateways": [...]}; empty lists mean the earlier period is as it was. A difference does NOT
    stop the run - it is recorded so the pages can say 'the earlier period changed: run the full period'."""
    from .db import TxnDayAgg
    before = window_from.isoformat()
    lo = date_from.isoformat()

    # POS side
    pos_now = _pos_digital_by_date({d: p for d, p in bill_files.items() if d >= lo}, before, digital_classes)
    t = R1BillLine.__table__
    carried = {d: (int(n), round(float(v or 0), 2)) for d, n, v in session.execute(
        select(t.c.business_date, func.count(), func.sum(t.c.amount))
        .where(t.c.run_id == new_run_id, t.c.business_date >= lo, t.c.business_date < before)
        .group_by(t.c.business_date))}
    pk = ParkedBillLine.__table__
    parked = {d: (int(n), round(float(v or 0), 2)) for d, n, v in session.execute(
        select(pk.c.business_date, func.count(), func.sum(pk.c.amount))
        .where(pk.c.run_id == new_run_id, pk.c.business_date >= lo, pk.c.business_date < before)
        .group_by(pk.c.business_date))}
    pos_diff = []
    for d in sorted(set(pos_now) | set(carried) | set(parked)):
        n_now, v_now = pos_now.get(d, (0, 0.0))
        n_c, v_c = carried.get(d, (0, 0.0))
        n_p, v_p = parked.get(d, (0, 0.0))
        if n_now != n_c + n_p or abs(v_now - (v_c + v_p)) > 0.005 * max(1, n_now):
            pos_diff.append({"date": d, "now": {"lines": n_now, "value": v_now},
                             "carried": {"lines": n_c + n_p, "value": round(v_c + v_p, 2)}})

    # Gateway side
    tx = TxnDayAgg.__table__
    base = {(d, g): (int(n or 0), round(float(v or 0), 2)) for d, g, n, v in session.execute(
        select(tx.c.business_date, tx.c.gateway, func.sum(tx.c.total_n), func.sum(tx.c.total_v))
        .where(tx.c.run_id == base_run_id, tx.c.business_date >= lo, tx.c.business_date < before)
        .group_by(tx.c.business_date, tx.c.gateway))}
    now: dict = {}
    for d, _store, g, n, v in pool_totals:
        if lo <= d < before:
            a, b = now.get((d, g), (0, 0.0))
            now[(d, g)] = (a + int(n), b + float(v))
    gw_diff = []
    for key in sorted(set(base) | set(now)):
        n0, v0 = base.get(key, (0, 0.0))
        n1, v1 = now.get(key, (0, 0.0))
        v1 = round(v1, 2)
        if n0 != n1 or abs(v0 - v1) > 0.005 * max(1, n1):
            gw_diff.append({"date": key[0], "gateway": key[1], "was": {"rows": n0, "value": v0},
                            "now": {"rows": n1, "value": v1}})

    changed = sorted({x["date"] for x in pos_diff} | {x["date"] for x in gw_diff})
    return {"changed_dates": changed, "pos": pos_diff[:200], "gateways": gw_diff[:200],
            "pos_dates_checked": len(pos_now)}
