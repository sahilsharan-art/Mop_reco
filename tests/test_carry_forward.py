"""Window runs: the carry-forward database functions (CLAUDE.md 6.59)."""
from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from mop_reco import carry_forward as cf  # noqa: E402
from mop_reco.db import (DigitalModeAgg, Exception_, ParkedBillLine, R1BillLine, ReconciliationResult, Run, TxnDayAgg,
                         get_engine, get_session, init_db)  # noqa: E402
from mop_reco.exceptions import CandidateException, sync_exceptions  # noqa: E402


@pytest.fixture
def session(tmp_path):
    engine = get_engine(tmp_path / "t.sqlite")
    init_db(engine)
    s = get_session(engine)
    yield s
    s.close()


def _run(session, rid, lo, hi, status="completed"):
    session.add(Run(id=rid, started_at=datetime(2026, 12, 1), business_dates=json.dumps([lo, hi]), status=status))
    session.commit()


def _line(rid, day, bill, matched, tier=None, gw=None, ref=None, amount=100.0, store="AAA"):
    return R1BillLine(run_id=rid, business_date=day, store=store, bill_no=bill, line_seq=1, mop="PAYTM EDC", mop_class="digital",
                      amount=amount, matched=matched, match_tier=tier, matched_gateway=gw, matched_txn_ref=ref,
                      status="matched" if matched else "open")


def _base(session):
    _run(session, 1, "2026-04-01", "2026-12-01")
    session.add_all([
        _line(1, "2026-10-01", "B1", True, "Tier 1", "paytm", "T1"),
        _line(1, "2026-10-02", "B2", True, "Matched (EDC OTHER)", "axis", None, 55.0, "BBB"),
        _line(1, "2026-10-03", "B3", False),
        _line(1, "2026-11-20", "B4", True, "Tier 1", "paytm", "T4"),
    ])
    session.add(ReconciliationResult(run_id=1, reconciliation="R1", business_date="2026-10-01", store="AAA", payload="{}",
                                     created_at=datetime(2026, 12, 1)))
    session.add(ParkedBillLine(run_id=1, business_date="2026-10-03", store="AAA", bill_no="P1", line_seq=1, mop="X", amount=9.0, awaiting_source="axis", reason="r"))
    session.commit()


def test_window_start_is_none_when_it_covers_the_whole_range():
    assert cf.window_start(date(2026, 4, 1), date(2026, 12, 9), 40) == date(2026, 10, 31)
    assert cf.window_start(date(2026, 12, 1), date(2026, 12, 9), 40) is None
    assert cf.window_start(date(2026, 4, 1), date(2026, 12, 9), 0) is None


def test_base_run_is_the_latest_completed_run_covering_the_earlier_period(session):
    _run(session, 1, "2026-04-01", "2026-11-30")
    _run(session, 2, "2026-04-01", "2026-12-07", status="partial")          # held: never a base
    _run(session, 3, "2026-12-01", "2026-12-07")                              # does not reach back
    _run(session, 4, "2026-04-01", "2026-11-25", status="failed")
    assert cf.find_base_run(session, date(2026, 4, 1), date(2026, 10, 31)).id == 1
    with pytest.raises(cf.WindowRunError, match="Run the full period"):
        cf.find_base_run(session, date(2026, 3, 1), date(2026, 10, 31))


def test_copy_takes_only_earlier_dates_and_all_tables(session):
    _base(session)
    _run(session, 2, "2026-04-01", "2026-12-09")
    copied = cf.copy_earlier_rows(session, 1, 2, date(2026, 4, 1), date(2026, 11, 1))
    assert copied["r1_bill_lines"] == 3 and copied["reconciliation_results"] == 1 and copied["parked_bill_lines"] == 1
    got = {r.bill_no for r in session.query(R1BillLine).filter_by(run_id=2)}
    assert got == {"B1", "B2", "B3"}                    # B4 (20 Nov) is in the window: not copied
    assert session.query(R1BillLine).filter_by(run_id=1).count() == 4          # the base is untouched
    c = session.query(R1BillLine).filter_by(run_id=2, bill_no="B2").one()
    assert (c.match_tier, c.matched_gateway, float(c.amount), c.store) == ("Matched (EDC OTHER)", "axis", 55.0, "BBB")


def test_carried_lines_tier1_has_no_date_tier2_has_date_and_store(session):
    _base(session)
    got = sorted(cf.carried_lines(session, 1, date(2026, 4, 1), date(2026, 11, 1)), key=str)
    assert ("paytm", "T1", 100.0, None, None) in got
    assert ("axis", None, 55.0, "2026-10-02", "BBB") in got
    assert len(got) == 2                                # the open B3 and the in-window B4 are not carried


def test_whole_range_summary_counts_carried_and_window_lines(session):
    _base(session)
    s = cf.whole_range_r1_summary(session, 1)
    assert (s["digital_bill_lines"], s["matched_total"], s["tier1_matched"], s["tier2_matched"], s["open_exceptions"]) == (4, 3, 2, 1, 1)
    assert s["matched_value"] == pytest.approx(255.0) and s["unmatched_value"] == pytest.approx(100.0)


def test_earlier_period_check_names_a_changed_date(session, tmp_path):
    _base(session)
    _run(session, 2, "2026-04-01", "2026-12-09")
    cf.copy_earlier_rows(session, 1, 2, date(2026, 4, 1), date(2026, 11, 1))
    session.add(TxnDayAgg(run_id=1, business_date="2026-10-01", store="AAA", gateway="paytm", total_n=5, total_v=500.0,
                          mapped_n=0, mapped_v=0.0, pool_n=5, pool_v=500.0, consumed_n=0, consumed_v=0.0))
    session.commit()
    # POS partitions: 10-01 matches the carried rows, 10-02 has an extra bill now (a restated date)
    files = {}
    for day, rows in {"2026-10-01": [(1, 100.0)], "2026-10-02": [(1, 55.0), (1, 30.0)], "2026-10-03": [(1, 100.0), (1, 9.0)]}.items():
        p = tmp_path / f"{day}.parquet"
        pd.DataFrame({"mop_class": ["digital"] * len(rows), "in_sale_universe": [True] * len(rows),
                      "amount": [a for _, a in rows]}).to_parquet(p, index=False)
        files[day] = str(p)
    pool_totals = [("2026-10-01", "AAA", "paytm", 5, 500.0)]
    out = cf.check_earlier_period(session, 1, 2, date(2026, 11, 1), date(2026, 4, 1), files, pool_totals, ["digital"])
    assert out["changed_dates"] == ["2026-10-02"]
    # and a restated gateway file is named too
    out = cf.check_earlier_period(session, 1, 2, date(2026, 11, 1), date(2026, 4, 1), files,
                                  [("2026-10-01", "AAA", "paytm", 6, 600.0)], ["digital"])
    assert out["changed_dates"] == ["2026-10-01", "2026-10-02"]
    assert out["gateways"][0]["was"]["rows"] == 5


def _cand(key, day, typ="bill_not_matched"):
    return CandidateException(exception_key=key, reconciliation="R1", type=typ, business_date=day, store="AAA", amount=10.0, detail={})


def test_a_window_run_does_not_auto_resolve_earlier_bill_exceptions(session):
    _run(session, 1, "2026-04-01", "2026-12-01")
    _run(session, 2, "2026-04-01", "2026-12-09")
    sync_exceptions(session, 1, [_cand("2026-10-05|AAA|OLD|X", "2026-10-05"), _cand("2026-11-20|AAA|NEW|X", "2026-11-20"),
                                 _cand("paytm|TX1", "2026-10-06", "unmapped_gateway_transaction")])
    # the window run sees none of them again (all cleared) but protects earlier bills
    sync_exceptions(session, 2, [], protect_bills_before="2026-11-01")
    st = {e.exception_key: e.status for e in session.query(Exception_)}
    assert st["2026-10-05|AAA|OLD|X"] == "open"                       # carried: untouched
    assert st["2026-11-20|AAA|NEW|X"] == "auto_resolved"              # in the window: cleared by the data
    assert st["paytm|TX1"] == "auto_resolved"                         # transactions are re-judged pool-wide
