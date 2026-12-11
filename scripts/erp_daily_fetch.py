"""The morning refresh: pull the last N days of POS bill lines and all petty-cash vouchers from the ERP into the warehouse.

    python scripts/erp_daily_fetch.py              # 40 days ending yesterday
    python scripts/erp_daily_fetch.py --days 40 --force

FETCH ONLY. It writes the warehouse (per-date Parquet partitions + the ERP manifest) and a log; it never starts a reconciliation and
writes nothing to the results tables, so the screens keep showing the last completed run until someone runs it (CLAUDE.md 6.51).

Refused (exit 2) unless POS and PTC are both configured to come from the ERP, because with 'file' the same code would read the Excel
folders. Skipped (exit 0, logged) while a reconciliation run is in progress - both write the same partitions - unless --force.
Exit 1 = the fetch failed. Exit 3 = it finished but YESTERDAY has no bill lines yet (the ERP night load had not reached it) or some days could not be read.
A day whose ERP read times out is read again (twice, on a fresh connection, 2 minutes apart; each read may take up to 45 minutes); a day that still fails is skipped, named in the
status file (`pos_dates_failed`) and left as it was, and the next fetch reads it again - one slow day no longer stops the other 39 (8 Dec 2026: day 9 of 40 timed out and the rest were lost).

Run through deploy\\run_in_app_env.ps1 so the production environment (ERP and database passwords, source settings) is set.
"""
import argparse
import json
import logging
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from mop_reco import erp_ingest, ingest  # noqa: E402
from mop_reco.config import load_config  # noqa: E402
from mop_reco.db import Run, get_engine, get_session  # noqa: E402

logger = logging.getLogger("erp_daily_fetch")
STATEMENT_TIMEOUT_S = 2700      # one day's read may take up to 45 minutes on the shared ERP server before it is retried


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=40, help="how many days, ending yesterday (default 40)")
    ap.add_argument("--force", action="store_true", help="fetch even while a reconciliation run is in progress")
    args = ap.parse_args()
    if args.days < 1:
        ap.error("--days must be at least 1")

    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    started = datetime.now()
    log_file = log_dir / f"erp_daily_fetch_{started:%Y-%m-%d}.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()])
    status_file = log_dir / "erp_daily_fetch_status.json"

    def write_status(**kw):
        body = {"started": started.isoformat(timespec="seconds"), "finished": datetime.now().isoformat(timespec="seconds"), **kw}
        tmp = status_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(body, indent=1), encoding="utf-8")
        tmp.replace(status_file)

    for source in ("pos_bill_wise", "ptc"):
        if ingest.source_mode(source) != "erp":
            msg = f"{source} is not set to come from the ERP (SOURCE_POS / SOURCE_PTC in production.env); refusing to read files here."
            logger.error(msg)
            write_status(result="refused", message=msg)
            return 2

    config = load_config()
    session = get_session(get_engine())
    today = date.today()
    d_to = today - timedelta(days=1)
    d_from = d_to - timedelta(days=args.days - 1)

    running = session.query(Run).filter(Run.status == "running").first()
    if running is not None and not args.force:
        msg = f"reconciliation run #{running.id} is in progress; fetch skipped so the two never write the same partitions. Next scheduled start will try again."
        logger.warning(msg)
        write_status(result="skipped", message=msg, date_from=d_from.isoformat(), date_to=d_to.isoformat())
        return 0

    logger.info(f"ERP fetch: POS {d_from} to {d_to} ({args.days} days) and all petty-cash vouchers")
    t0 = time.perf_counter()
    try:
        df, pos_report = erp_ingest.ingest_pos_from_erp(config, session, d_from, d_to, on_progress=lambda m: logger.info(m),
                                                        statement_timeout_s=STATEMENT_TIMEOUT_S, retries=2, retry_wait_s=120, skip_failed=True, reuse_hours=0)
        failed_days = list(pos_report.breakdown.get("erp_failed_days") or [])
        pos_secs = time.perf_counter() - t0
        pos_dates = pos_report.business_dates or []
        per_day = df.groupby(df["business_date"].astype(str).str[:10]).size().to_dict() if len(df) else {}
        logger.info(f"POS: {len(df):,} bill lines on {len(per_day)} of {args.days} dates in {pos_secs:.0f}s")
        t1 = time.perf_counter()
        for attempt in (1, 2, 3):
            try:
                ptc_df, ptc_report = ingest.ingest_ptc(config, session)
                break
            except Exception:  # noqa: BLE001 - retried; the third failure is raised and recorded
                if attempt == 3:
                    raise
                logger.warning(f"PTC read attempt {attempt} failed; retrying in 120 s", exc_info=True)
                time.sleep(120)
        ptc_secs = time.perf_counter() - t1
        ptc_dates = ptc_report.business_dates or []
        logger.info(f"PTC: {len(ptc_df):,} vouchers, {ptc_dates[0] if ptc_dates else '-'} to {ptc_dates[-1] if ptc_dates else '-'}, "
                    f"{int(ptc_df['is_deposit'].sum()):,} deposit vouchers, in {ptc_secs:.0f}s")
    except Exception as exc:  # noqa: BLE001 - named in the log and the status file; the next day's run tries again
        logger.exception("ERP fetch FAILED")
        write_status(result="failed", message=f"{type(exc).__name__}: {exc}", date_from=d_from.isoformat(), date_to=d_to.isoformat())
        return 1

    wanted = [(d_from + timedelta(days=i)).isoformat() for i in range(args.days)]
    empty = [d for d in wanted if d not in per_day]
    if empty:
        logger.warning(f"{len(empty)} date(s) in the window have no POS bill lines: {', '.join(empty)}")
    if failed_days:
        logger.warning(f"{len(failed_days)} date(s) could not be read and were left as they were: {', '.join(failed_days)}")
    yesterday_ok = d_to.isoformat() in per_day and d_to.isoformat() not in failed_days
    if not yesterday_ok:
        logger.warning(f"yesterday ({d_to}) has NO POS bill lines yet - the ERP night load may not have reached it")
    write_status(
        result="ok" if yesterday_ok and not failed_days else ("ok_with_failed_days" if yesterday_ok else "ok_yesterday_missing"),
        pos_dates_failed=failed_days,
        date_from=d_from.isoformat(), date_to=d_to.isoformat(), days=args.days,
        pos_lines=int(len(df)), pos_dates=len(per_day), pos_total_amount=round(float(df["amount"].sum()), 2) if len(df) else 0.0,
        pos_dates_empty=empty, ptc_vouchers=int(len(ptc_df)), ptc_deposit_vouchers=int(ptc_df["is_deposit"].sum()),
        ptc_first=ptc_dates[0] if ptc_dates else None, ptc_last=ptc_dates[-1] if ptc_dates else None,
        seconds=round(time.perf_counter() - t0),
    )
    return 0 if yesterday_ok and not failed_days else 3


if __name__ == "__main__":
    sys.exit(main())
