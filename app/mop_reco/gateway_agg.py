"""The gateway MDR totals, computed once per run (2026-12-03).

`persist` groups every settled gateway transaction of the run's range by (business date, store, gateway, channel, mode) and writes the totals to
`gateway_day_agg`; `small_frame` answers the V2 "MDR by store" drill-down from that table in SQL, with the same frame and the same notes the live
path (`api_v2_drill.aggregated`, which reads about a month of gateway files) builds. A run with no rows in the table is older than it: `small_frame`
returns None and the caller keeps the live path - also for a period that reaches outside the range `persist` covered.

Nothing here is a new rule - the rows come from `gateway_frame.gateway_frame`, the builder the live path always used.
"""
from __future__ import annotations

import calendar
import json
import logging
from datetime import date

import pandas as pd
from sqlalchemy import func

from . import store_scope
from .db import GatewayDayAgg, Run
from .gateway_frame import gateway_frame

logger = logging.getLogger(__name__)

CHUNK = 5000
NOTES_KEY = "gateway_day_agg"     # Run.notes[NOTES_KEY] = {"date_from", "date_to", "rows"}: the range `persist` actually covered
GROUP = ["business_date", "store", "gateway", "channel", "mode"]
SMALL_COLUMNS = ["store", "channel", "mode", "gateway", "transactions", "gross", "mdr", "gst", "net"]


def _months(date_from: date, date_to: date):
    """Calendar months of [date_from, date_to], each clipped to the range, so memory stays bounded."""
    cur = date(date_from.year, date_from.month, 1)
    while cur <= date_to:
        last = date(cur.year, cur.month, calendar.monthrange(cur.year, cur.month)[1])
        yield max(cur, date_from), min(last, date_to)
        cur = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)


def persist(session, run_id: int, date_from: date, date_to: date) -> int:
    """Write the run's totals, replacing any it already has (never appending). Returns the rows written."""
    session.query(GatewayDayAgg).filter(GatewayDayAgg.run_id == run_id).delete()
    written = 0
    for lo, hi in _months(date_from, date_to):
        frame, _ = gateway_frame(session, run_id, lo, hi, False, include_other=True)
        if frame.empty:
            continue
        grouped = frame.groupby(GROUP, as_index=False).agg(
            transactions=("gross", "size"), gross=("gross", "sum"), mdr=("mdr", "sum"), gst=("gst", "sum"), net=("net", "sum"))
        records = [{"run_id": run_id, "business_date": r.business_date, "store": r.store, "gateway": r.gateway, "channel": r.channel, "mode": r.mode,
                    "transactions": int(r.transactions), "gross": float(r.gross), "mdr": float(r.mdr), "gst": float(r.gst), "net": float(r.net)}
                   for r in grouped.itertuples(index=False)]
        for i in range(0, len(records), CHUNK):
            session.execute(GatewayDayAgg.__table__.insert(), records[i:i + CHUNK])
        written += len(records)
        logger.info(f"gateway_day_agg run {run_id}: {lo}..{hi} -> {len(records):,} rows")
    _record_range(session, run_id, date_from, date_to, written)
    session.commit()
    return written


def _record_range(session, run_id: int, date_from: date, date_to: date, rows: int) -> None:
    """Remember, on the run itself, the range `persist` covered. `small_frame` only answers a period inside it: the live path reads every warehouse
    file of the period (including rows dated outside the run, e.g. the 1 October rows of a September file), the stored totals never saw those."""
    run = session.get(Run, run_id)
    if run is None:
        return
    try:
        notes = json.loads(run.notes) if run.notes else {}
    except ValueError:
        notes = {}
    if not isinstance(notes, dict):
        return
    notes[NOTES_KEY] = {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "rows": rows}
    run.notes = json.dumps(notes, default=str)


def persisted_range(session, run_id: int):
    """(first, last) date `persist` covered for this run, or None when it never ran (or the run notes do not say)."""
    run = session.get(Run, run_id)
    try:
        info = (json.loads(run.notes) if run is not None and run.notes else {}).get(NOTES_KEY)
        return date.fromisoformat(info["date_from"]), date.fromisoformat(info["date_to"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def small_frame(session, run_id: int, lo: date, hi: date, scope):
    """(small, notes) exactly as `api_v2_drill.aggregated` builds them (small: store, channel, mode, gateway, transactions, gross, mdr, gst, net;
    notes: what the period holds that no figure counts), read from the stored totals. None when the run has no stored rows (an older run)."""
    A = GatewayDayAgg
    covered = persisted_range(session, run_id)
    if covered is None or lo < covered[0] or hi > covered[1]:
        return None            # an older run, or a period reaching past what was stored: the caller keeps the live path (the only one that sees those files)
    if session.query(A.id).filter(A.run_id == run_id).first() is None:
        return None
    cols = [A.store, A.channel, A.mode, A.gateway]
    q = session.query(*cols, func.sum(A.transactions), func.sum(A.gross), func.sum(A.mdr), func.sum(A.gst), func.sum(A.net)).filter(
        A.run_id == run_id, A.business_date >= lo.isoformat(), A.business_date <= hi.isoformat())
    if scope:
        q = q.filter(store_scope.clause(A.store, scope))
    rows = q.group_by(*cols).all()
    small = pd.DataFrame([tuple(r) for r in rows], columns=SMALL_COLUMNS)
    small["transactions"] = small["transactions"].astype("int64")
    for c in ("gross", "mdr", "gst", "net"):
        small[c] = small[c].astype("float64")
    # the live path's groupby sorts on these four keys (Python string order); sort here too, never rely on the database's collation
    small = small.sort_values(["store", "channel", "mode", "gateway"]).reset_index(drop=True)

    # The notes describe the whole PERIOD, never the store scope (the live path builds them before any store filter), so they are read unscoped.
    held = session.query(A.gateway, A.mode, func.sum(A.transactions), func.sum(A.gross)).filter(
        A.run_id == run_id, A.business_date >= lo.isoformat(), A.business_date <= hi.isoformat()).group_by(A.gateway, A.mode).all()
    count = {(g, m): int(n or 0) for g, m, n, _ in held}
    value = {(g, m): float(v or 0.0) for g, m, _, v in held}
    notes = []
    if count.get(("paytm", "other"), 0):
        notes.append(f"{count[('paytm', 'other')]:,} Paytm transaction(s) of Rs {value[('paytm', 'other')]:,.2f} have a payment mode "
                     "that is neither UPI nor card; they are in no figure here.")
    if count.get(("bajaj", "unclassified"), 0):
        notes.append(f"{count[('bajaj', 'unclassified')]:,} Bajaj transaction(s) of Rs {value[('bajaj', 'unclassified')]:,.2f} "
                     "have no matched bill, and Bajaj's own file cannot tell UPI from card; they appear only in Total digital, as 'unclassified'.")
    if any(g == "bajaj" for g, _ in count):
        notes.append("Bajaj reports one MDR figure and no separate GST.")
    return small[~((small["gateway"] == "paytm") & (small["mode"] == "other"))].reset_index(drop=True), notes
