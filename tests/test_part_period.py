"""Part-period runs and the sub-period guard (CLAUDE.md 6.60).

Incident behind it: runs 12, 14 and 17 (a December-only range) became the 'latest completed run', so every page read April-November as
'not reconciled', 6,337 exceptions were auto-resolved and 463 manual matches orphaned. A part-period run re-matches only From..To and carries
the earlier period forward; a run that would cover less than the latest completed run is refused.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from mop_reco import carry_forward as cf, runs
from mop_reco.config import load_config
from mop_reco.db import Run, get_engine, get_session, init_db


@pytest.fixture
def session(tmp_path):
    s = get_session(init_db(get_engine(tmp_path / "t.db")))
    yield s
    s.close()


def _run(session, rid, lo, hi, status="completed"):
    session.add(Run(id=rid, started_at=__import__("datetime").datetime(2026, 12, 9, 12, 0), business_dates=json.dumps([lo, hi]), status=status))
    session.commit()


def _damaged_history(session):
    _run(session, 11, "2026-04-01", "2026-10-31")
    _run(session, 13, "2026-04-01", "2026-12-07")
    _run(session, 14, "2026-12-01", "2026-12-13")          # the December-only run that broke the pages
    _run(session, 17, "2026-12-01", "2026-12-13")


def test_a_part_period_keeps_everything_before_from_and_names_the_run_it_comes_from(session):
    _damaged_history(session)
    plan = cf.plan_part_period(session, date(2026, 12, 1), date(2026, 12, 13))
    assert plan["full"] is False
    assert plan["date_from"] == date(2026, 4, 1) and plan["window_from"] == date(2026, 12, 1) and plan["date_to"] == date(2026, 12, 13)
    assert plan["base_run"] == 13                                   # never the December-only runs 14 / 17
    assert plan["carried_days"] == 244 and plan["matched_days"] == 13


def test_the_part_must_reach_the_end_of_what_the_base_run_holds(session):
    _run(session, 13, "2026-04-01", "2026-12-07")
    with pytest.raises(cf.WindowRunError, match="would drop out"):
        cf.plan_part_period(session, date(2026, 11, 1), date(2026, 11, 30))     # re-running November alone would lose 1-7 December


def test_a_part_from_the_start_of_the_period_is_an_ordinary_run(session):
    _run(session, 13, "2026-04-01", "2026-12-07")
    assert cf.plan_part_period(session, date(2026, 4, 1), date(2026, 12, 13))["full"] is True
    assert cf.plan_part_period(session, date(2026, 4, 1), date(2026, 12, 13))["window_from"] is None


def test_a_held_or_failed_run_is_never_the_base(session):
    _run(session, 10, "2026-04-01", "2026-12-07", status="partial")
    _run(session, 11, "2026-04-01", "2026-12-07", status="failed")
    # nothing completed earlier -> an ordinary run, never a carry from a held run
    assert cf.plan_part_period(session, date(2026, 12, 1), date(2026, 12, 13))["full"] is True


def test_a_gap_between_the_base_run_and_the_part_is_refused(session):
    _run(session, 13, "2026-04-01", "2026-10-31")
    with pytest.raises(cf.WindowRunError, match="cannot be carried forward"):
        cf.plan_part_period(session, date(2026, 12, 1), date(2026, 12, 13))      # 1 Nov - 30 Nov would be missing


def test_a_run_that_covers_less_than_the_latest_completed_run_is_refused(session):
    _run(session, 13, "2026-04-01", "2026-12-07")
    with pytest.raises(cf.SubPeriodRunError, match="only that part"):
        cf.check_not_sub_period(session, date(2026, 12, 1), date(2026, 12, 13))
    with pytest.raises(cf.SubPeriodRunError):
        cf.check_not_sub_period(session, date(2026, 4, 1), date(2026, 11, 30))   # shorter at the end
    cf.check_not_sub_period(session, date(2026, 4, 1), date(2026, 12, 13))        # the whole period and more: fine
    cf.check_not_sub_period(session, date(2026, 3, 1), date(2026, 12, 7))


def test_the_guard_is_silent_when_nothing_has_been_reconciled(session):
    cf.check_not_sub_period(session, date(2026, 12, 1), date(2026, 12, 13))
    _run(session, 5, "2026-04-01", "2026-12-07", status="partial")
    cf.check_not_sub_period(session, date(2026, 12, 1), date(2026, 12, 13))      # a held run does not count


def test_a_refused_run_leaves_no_trace_in_the_run_history(session):
    _run(session, 13, "2026-04-01", "2026-12-07")
    with pytest.raises(cf.SubPeriodRunError):
        runs.run_reconciliation(load_config(), session, date(2026, 12, 1), date(2026, 12, 13), triggered_by="t")
    assert [r.id for r in session.query(Run).order_by(Run.id)] == [13]
