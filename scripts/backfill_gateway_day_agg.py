"""Fill `gateway_day_agg` for a run that predates it (the V2 "MDR by store" drill-down reads it instead of the gateway files).

    python scripts/backfill_gateway_day_agg.py [run_id]

Uses the run's own date range (first and last of `Run.business_dates`); default run = the latest completed one. Existing rows for that run are
replaced. Adds rows to a derived table only; no source file, bill line or exception is touched. The gateway files are read month by month, and the
saved bill lines of the run give Bajaj's UPI / card split.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from sqlalchemy import func  # noqa: E402

from mop_reco import gateway_agg  # noqa: E402
from mop_reco.db import MopDayAgg, Run, get_engine, get_session, init_db  # noqa: E402

logger = logging.getLogger("backfill_gateway_day_agg")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id", nargs="?", type=int)
    args = ap.parse_args()

    session = get_session(init_db(get_engine()))
    run = (session.get(Run, args.run_id) if args.run_id else
           session.query(Run).filter(Run.status == "completed").order_by(Run.id.desc()).first())
    if run is None:
        logger.error("no such run")
        return 2
    # `Run.business_dates` is [first, last] (either may be null when the run had no explicit range) or, on older runs, the list of dates:
    # take the first and last real date; with none, fall back to the dates the run's own mop_day_agg rows cover (never a typed date, rule 8).
    dates = sorted(d for d in json.loads(run.business_dates or "[]") if d)
    if not dates:
        first, last = session.query(func.min(MopDayAgg.business_date), func.max(MopDayAgg.business_date)).filter(MopDayAgg.run_id == run.id).one()
        dates = [d for d in (first, last) if d]
    if not dates:
        logger.error(f"run #{run.id} has no business dates")
        return 2
    lo, hi = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
    logger.info(f"run #{run.id} ({run.status}): {lo}..{hi}")
    t = time.perf_counter()
    n = gateway_agg.persist(session, run.id, lo, hi)
    logger.info(f"wrote {n:,} gateway_day_agg rows for run #{run.id} in {time.perf_counter() - t:,.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
