"""The ERP as a run source (mop_reco/erp_ingest.py + the dispatch in ingest.py). The ERP is a fake; the warehouse is a temp folder."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mop_reco import erp, erp_ingest, erp_source, ingest
from mop_reco.config import load_config
from test_erp_source import BILLS, PTC_COLS, POS_FULL, FakeErp, _pos_row, _ptc_row

CONFIG = load_config()
TODAY = date(2026, 11, 24)


class Erp(FakeErp):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.closed = False

    def execute(self, sql, params=None):
        s = " ".join(sql.split()).lower()
        if s.startswith("select min(business_date), max(business_date) from"):
            dates = [r[2] for r in self.ptc_rows] if self.ptc_rows else []
            return type("C", (), {"fetchall": lambda _s: [(min(dates), max(dates))] if dates else [(None, None)]})()
        return super().execute(sql, params)

    def close(self):
        self.closed = True

    def data_queries(self):
        return [p for s, p in self.executed if "from gold_mop.pos_bill_lines where business_date" in " ".join(s.split()).lower()]


def bills_on(day: datetime):
    rows = []
    for b in BILLS:
        r = list(_pos_row(b, POS_FULL))
        r[POS_FULL.index("business_date")] = day
        rows.append(tuple(r))
    return rows


@pytest.fixture
def wh(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest, "WAREHOUSE_ROOT", tmp_path)
    return tmp_path


def use(monkeypatch, fake):
    monkeypatch.setattr(erp, "connect", lambda *a, **k: fake)
    return fake


# --- the mode setting ---------------------------------------------------------------------------------------------

def test_the_default_is_the_files_and_a_bad_value_is_refused(monkeypatch):
    monkeypatch.delenv("MOP_SOURCE_POS", raising=False)
    monkeypatch.delenv("MOP_SOURCE_PTC", raising=False)
    assert ingest.source_mode("pos_bill_wise") == "file" and ingest.source_mode("ptc") == "file"
    monkeypatch.setenv("MOP_SOURCE_POS", " ERP ")
    assert ingest.source_mode("pos_bill_wise") == "erp"
    monkeypatch.setenv("MOP_SOURCE_PTC", "excel")
    with pytest.raises(ingest.IngestError, match="'file' or 'erp'"):
        ingest.source_mode("ptc")


def test_erp_mode_routes_the_pos_reader_to_the_erp(monkeypatch):
    monkeypatch.setenv("MOP_SOURCE_POS", "erp")
    sentinel = (pd.DataFrame(), "report")
    monkeypatch.setattr(erp_ingest, "ingest_pos_from_erp", lambda config, session, d1, d2, on_progress=None: sentinel)
    assert ingest.ingest_pos_bill_wise(CONFIG, None, date_from="2026-07-20", date_to="2026-07-20") is sentinel


# --- POS ----------------------------------------------------------------------------------------------------------

def test_a_date_range_is_required(wh, monkeypatch):
    use(monkeypatch, Erp(POS_FULL, []))
    with pytest.raises(ingest.IngestError, match="date range"):
        erp_ingest.ingest_pos_from_erp(CONFIG, None, None, None)
    with pytest.raises(ingest.IngestError, match="before its start"):
        erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-07-20", "2026-07-19")


def test_pos_is_pulled_a_day_at_a_time_cached_and_reported(wh, monkeypatch):
    fake = use(monkeypatch, Erp(POS_FULL, bills_on(datetime(2026, 7, 20))))
    df, report = erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-07-19", "2026-07-21", today=TODAY)
    assert len(fake.data_queries()) == 3                                            # one half-open query per day
    assert fake.closed and len(df) == len(BILLS)
    assert report.rows_read == len(df) and report.business_dates == ["2026-07-20"]
    assert set(report.warehouse_paths) == {"2026-07-20"} and Path(report.warehouse_paths["2026-07-20"]).is_file()
    assert report.files[0].path == erp_ingest.POS_SOURCE_LABEL
    assert any("ERP" in n for n in report.notes)
    manifest = json.loads((wh / "pos_bill_wise" / "_erp_manifest.json").read_text())
    assert set(manifest["days"]) == {"2026-07-19", "2026-07-20", "2026-07-21"} and manifest["days"]["2026-07-20"]["rows"] == len(BILLS)
    assert manifest["days"]["2026-07-19"]["rows"] == 0                              # an empty day is remembered, not re-asked forever


def test_older_days_come_from_the_cache_and_recent_days_are_pulled_again(wh, monkeypatch):
    old, recent = datetime(2026, 7, 20), datetime(2026, 11, 20)
    fake = use(monkeypatch, Erp(POS_FULL, bills_on(old) + bills_on(recent)))
    erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-07-20", "2026-07-20", today=TODAY)
    erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-11-20", "2026-11-20", today=TODAY)
    before = len(fake.data_queries())
    df, report = erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-07-20", "2026-11-20", today=TODAY, reuse_hours=0)       # the original rule (the config now reuses a pull under 20 hours old)
    new = fake.data_queries()[before:]
    pulled = {p[0].date() for p in new}
    # 2026-07-20 is older than the 65-day window and cached: not asked again. Every date from 2026-09-20 on is inside the window.
    assert date(2026, 7, 20) not in pulled and date(2026, 11, 20) in pulled and date(2026, 9, 20) in pulled
    assert len(df) == 2 * len(BILLS) and len(report.business_dates) == 2


def test_a_day_the_erp_no_longer_holds_loses_its_stale_partition(wh, monkeypatch):
    (wh / "pos_bill_wise").mkdir()
    stale = wh / "pos_bill_wise" / "2026-11-21.parquet"
    pd.DataFrame({"bill_no": ["X"]}).to_parquet(stale)
    use(monkeypatch, Erp(POS_FULL, bills_on(datetime(2026, 11, 22))))
    df, report = erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-11-21", "2026-11-22", today=TODAY)
    assert not stale.exists() and "2026-11-21" not in report.warehouse_paths and report.business_dates == ["2026-11-22"]


def test_the_file_derived_partitions_are_copied_aside_once(wh, monkeypatch):
    part = wh / "pos_bill_wise"
    part.mkdir()
    pd.DataFrame({"bill_no": ["FILE"]}).to_parquet(part / "2026-07-01.parquet")
    use(monkeypatch, Erp(POS_FULL, bills_on(datetime(2026, 7, 20))))
    erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-07-20", "2026-07-20", today=TODAY)
    saved = wh / "_file_baseline" / "pos_bill_wise" / "2026-07-01.parquet"
    assert saved.is_file() and pd.read_parquet(saved)["bill_no"].tolist() == ["FILE"]
    (saved).write_bytes(b"changed")                                                 # a second run must not copy over the baseline again
    erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-07-20", "2026-07-20", today=TODAY)
    assert saved.read_bytes() == b"changed"


def test_no_rows_at_all_is_an_error_not_an_empty_success(wh, monkeypatch):
    use(monkeypatch, Erp(POS_FULL, []))
    with pytest.raises(ingest.IngestError, match="no POS bill lines"):
        erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-07-20", "2026-07-21", today=TODAY)


def test_an_unready_view_stops_the_run_with_its_reason(wh, monkeypatch):
    use(monkeypatch, Erp([c for c in POS_FULL if c != "edc_response"], []))
    with pytest.raises(erp_source.ErpSchemaError, match="edc_response"):
        erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-07-20", "2026-07-20", today=TODAY)


# --- petty cash ---------------------------------------------------------------------------------------------------

def test_ptc_whole_view_partitions_deposits_and_stale_partitions(wh, monkeypatch):
    d1, d2 = datetime(2026, 7, 20), datetime(2026, 7, 22)
    rows = [_ptc_row("ABD", d1, "V1", "PAYMENT", "Cash/CMS Deposit", "CMS-RECD.", -87937.0),
            _ptc_row("ABD", d1, "V2", "PAYMENT", "Tea", "EXP", -320.0),
            _ptc_row("AGT", d2, "V3", "RECEIVE", "Income", "INC", 150.0)]
    part = wh / "ptc"
    part.mkdir()
    for name in ("2026-03-02", "2026-07-21"):                                        # before the ERP range (kept) / inside the range, not in the ERP (removed)
        pd.DataFrame({"store": ["Z"]}).to_parquet(part / f"{name}.parquet")
    use(monkeypatch, Erp(POS_FULL, [], PTC_COLS, rows))
    df, report = erp_ingest.ingest_ptc_from_erp(CONFIG, None)
    assert len(df) == 3 and report.rows_read == 3 and report.business_dates == ["2026-07-20", "2026-07-22"]
    assert report.breakdown["deposit_vouchers"] == 1 and report.breakdown["deposit_total"] == 87937.0
    assert (part / "2026-07-20.parquet").is_file() and (part / "2026-03-02.parquet").is_file() and not (part / "2026-07-21.parquet").exists()
    assert report.files[0].path == erp_ingest.PTC_SOURCE_LABEL and any("ERP" in n for n in report.notes)
    assert (wh / "_file_baseline" / "ptc" / "2026-07-21.parquet").is_file()


def test_ptc_with_no_vouchers_is_an_error(wh, monkeypatch):
    use(monkeypatch, Erp(POS_FULL, [], PTC_COLS, []))
    with pytest.raises(ingest.IngestError, match="no petty-cash"):
        erp_ingest.ingest_ptc_from_erp(CONFIG, None)


def test_the_days_to_pull_rule():
    part = Path("nowhere")
    days = [date(2026, 7, 20), date(2026, 9, 25), date(2026, 11, 20)]
    manifest = {"days": {"2026-07-20": {"rows": 5}, "2026-09-25": {"rows": 5}}}
    # window starts 2026-09-20: 07-20 cached (partition missing -> pulled again because rows > 0), 09-25 and 11-20 inside / never pulled
    assert erp_ingest.days_to_pull(days, manifest, TODAY, 65, part) == days
    manifest["days"]["2026-07-20"]["rows"] = 0                                       # an empty cached day needs no partition
    assert erp_ingest.days_to_pull(days, manifest, TODAY, 65, part) == days[1:]


class _FlakyErp(Erp):
    """Fails the data read of one chosen day a set number of times (the shared ERP server cancelling a statement)."""
    def __init__(self, *a, bad_day=None, failures=1, **k):
        super().__init__(*a, **k)
        self.bad_day, self.failures_left = bad_day, failures

    def execute(self, sql, params=None):
        s = " ".join(sql.split()).lower()
        if self.bad_day and "from gold_mop.pos_bill_lines where business_date" in s and params and params[0] == self.bad_day and self.failures_left > 0:
            self.failures_left -= 1
            raise RuntimeError("canceling statement due to statement timeout")
        return super().execute(sql, params)


def _flaky(monkeypatch, bad_day, failures):
    fake = _FlakyErp(POS_FULL, bills_on(datetime(2026, 11, 22)) + bills_on(datetime(2026, 11, 23)), bad_day=bad_day, failures=failures)
    monkeypatch.setattr(erp, "connect", lambda *a, **k: fake)
    monkeypatch.setattr(erp_ingest.time, "sleep", lambda s: None)
    return fake


def test_a_day_that_times_out_is_read_again_when_retries_are_asked_for(wh, monkeypatch):
    _flaky(monkeypatch, datetime(2026, 11, 22), failures=1)
    df, report = erp_ingest.ingest_pos_from_erp(CONFIG, None, date(2026, 11, 22), date(2026, 11, 23), today=TODAY, retries=1, skip_failed=True)
    assert report.breakdown["erp_failed_days"] == []
    assert sorted(pd.to_datetime(df["business_date"]).dt.date.unique()) == [date(2026, 11, 22), date(2026, 11, 23)]


def test_a_day_that_keeps_failing_is_skipped_named_and_left_unpulled_while_the_others_load(wh, monkeypatch):
    _flaky(monkeypatch, datetime(2026, 11, 22), failures=99)
    df, report = erp_ingest.ingest_pos_from_erp(CONFIG, None, date(2026, 11, 22), date(2026, 11, 23), today=TODAY, retries=1, skip_failed=True)
    assert report.breakdown["erp_failed_days"] == ["2026-11-22"]
    assert "2026-11-22" in " ".join(report.notes)
    assert sorted(pd.to_datetime(df["business_date"]).dt.date.unique()) == [date(2026, 11, 23)]
    manifest = json.loads((wh / "pos_bill_wise" / "_erp_manifest.json").read_text())
    assert "2026-11-22" not in manifest["days"] and "2026-11-23" in manifest["days"]      # the next fetch reads the failed day again


def test_without_the_options_a_failed_day_still_stops_the_load_as_a_run_requires(wh, monkeypatch):
    _flaky(monkeypatch, datetime(2026, 11, 22), failures=99)
    with pytest.raises(RuntimeError, match="statement timeout"):
        erp_ingest.ingest_pos_from_erp(CONFIG, None, date(2026, 11, 22), date(2026, 11, 23), today=TODAY)


def test_a_day_read_from_the_erp_recently_is_not_read_again_when_reuse_hours_is_set(tmp_path):
    from datetime import timedelta
    part = tmp_path
    now = datetime(2026, 12, 8, 11, 0, 0)
    days = [date(2026, 12, 6), date(2026, 12, 7), date(2026, 12, 8)]
    for d in days[:2]:
        pd.DataFrame({"x": [1]}).to_parquet(part / f"{d.isoformat()}.parquet")
    manifest = {"days": {
        "2026-12-06": {"pulled_at": (now - timedelta(hours=4)).isoformat(), "rows": 1},      # this morning: reused
        "2026-12-07": {"pulled_at": (now - timedelta(hours=30)).isoformat(), "rows": 1},     # yesterday: read again
    }}                                                                                       # 08/12 never pulled: read
    assert erp_ingest.days_to_pull(days, manifest, date(2026, 12, 8), 65, part, reuse_hours=20, now=now) == [date(2026, 12, 7), date(2026, 12, 8)]
    assert erp_ingest.days_to_pull(days, manifest, date(2026, 12, 8), 65, part, reuse_hours=0, now=now) == days          # off: the original rule
    (part / "2026-12-06.parquet").unlink()                                                    # a reused day whose partition is gone is read
    assert date(2026, 12, 6) in erp_ingest.days_to_pull(days, manifest, date(2026, 12, 8), 65, part, reuse_hours=20, now=now)


def test_a_run_uses_a_pull_made_hours_ago_and_reads_only_what_is_new(wh, monkeypatch):
    recent, newest = datetime(2026, 11, 20), datetime(2026, 11, 21)
    fake = use(monkeypatch, Erp(POS_FULL, bills_on(recent) + bills_on(newest)))
    erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-11-20", "2026-11-20", today=TODAY, reuse_hours=0)     # the morning fetch
    before = len(fake.data_queries())
    df, report = erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-11-20", "2026-11-21", today=TODAY)        # a run: config reuse = 20 hours
    pulled = {p[0].date() for p in fake.data_queries()[before:]}
    assert pulled == {date(2026, 11, 21)}                                                                     # only the day never pulled is read
    assert len(df) == 2 * len(BILLS)                                                                          # the reused day is still in the data


def test_the_config_turns_reuse_on_and_the_fetch_never_reuses():
    assert erp_ingest.reuse_pull_hours(CONFIG) == 20
    assert 'reuse_hours=0' in (Path(__file__).resolve().parents[1] / "scripts" / "erp_daily_fetch.py").read_text(encoding="utf-8")


# --- a window / part-period run does not re-read the days it carries (CLAUDE.md 6.62) ----------------------------------

def test_days_before_the_window_are_kept_as_pulled_but_a_missing_one_is_still_read(tmp_path):
    days = [date(2026, 10, 20), date(2026, 11, 10), date(2026, 11, 20), date(2026, 11, 22)]
    part = tmp_path
    (part / "2026-10-20.parquet").write_bytes(b"x"); (part / "2026-11-10.parquet").write_bytes(b"x")      # stored copies exist
    manifest = {"days": {"2026-10-20": {"rows": 5}, "2026-11-10": {"rows": 5}, "2026-11-20": {"rows": 5}}}      # 11-22 was never pulled
    plain = erp_ingest.days_to_pull(days, manifest, TODAY, 65, part)
    assert date(2026, 10, 20) in plain and date(2026, 11, 10) in plain                                          # a plain run reads every day in the window again
    frozen = erp_ingest.days_to_pull(days, manifest, TODAY, 65, part, frozen_before=date(2026, 11, 20))
    assert frozen == [date(2026, 11, 20), date(2026, 11, 22)]                                                   # only the window's own days
    # a day before the window that was never pulled, or whose stored copy has gone, is still read: nothing is taken from a day that is not there
    (part / "2026-11-10.parquet").unlink()
    manifest["days"].pop("2026-10-20")
    assert erp_ingest.days_to_pull(days, manifest, TODAY, 65, part, frozen_before=date(2026, 11, 20)) == days
    # an empty day needs no stored copy
    manifest["days"]["2026-10-20"] = {"rows": 0}; manifest["days"]["2026-11-10"] = {"rows": 0}
    assert erp_ingest.days_to_pull(days, manifest, TODAY, 65, part, frozen_before=date(2026, 11, 20)) == [date(2026, 11, 20), date(2026, 11, 22)]


def test_a_window_run_reads_only_its_own_days_and_says_what_it_kept(wh, monkeypatch):
    fake = use(monkeypatch, Erp(POS_FULL, bills_on(datetime(2026, 11, 5)) + bills_on(datetime(2026, 11, 22))))
    erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-11-05", "2026-11-19", today=TODAY, reuse_hours=0)       # earlier, an ordinary pull of every day
    before = len(fake.data_queries())
    df, report = erp_ingest.ingest_pos_from_erp(CONFIG, None, "2026-11-05", "2026-11-22", today=TODAY, reuse_hours=0, frozen_before="2026-11-20")
    pulled = {p[0].date() for p in fake.data_queries()[before:]}
    assert min(pulled) == date(2026, 11, 20) and date(2026, 11, 5) not in pulled and len(pulled) == 3          # 20, 21, 22
    assert len(df) == 2 * len(BILLS)                                                                           # the carried day is still in the data
    assert report.breakdown["erp_kept_earlier_days"] == 15 and any("not read again" in n for n in report.notes)


def test_without_frozen_before_nothing_changes_and_the_setting_can_restore_the_old_rule():
    assert erp_ingest.pull_earlier_in_window_runs(CONFIG) is False
    class C:   # a configuration that turns the old rule back on
        raw = {"erp": {"window_run_pull_earlier": True}}
    assert erp_ingest.pull_earlier_in_window_runs(C) is True
    src = (Path(__file__).resolve().parents[1] / "app" / "mop_reco" / "runs.py").read_text(encoding="utf-8")
    assert "window_from is not None and not erp_ingest_mod.pull_earlier_in_window_runs(config)" in src
