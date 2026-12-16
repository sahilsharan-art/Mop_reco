"""The per-file parse cache (CLAUDE.md 6.61): a hit is IDENTICAL to a cold parse, and anything that changes the file,
the reader, or the switch makes it parse again. Self-contained: synthetic files, no real source folders needed."""

from __future__ import annotations

import csv
import io
import logging
import os
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import mop_reco.ingest as ing
from mop_reco import parse_cache
from mop_reco.config import load_config


@pytest.fixture(autouse=True)
def isolated_warehouse(tmp_path, monkeypatch):
    monkeypatch.setattr(ing, "WAREHOUSE_ROOT", tmp_path / "warehouse")
    monkeypatch.delenv("MOP_PARSE_CACHE", raising=False)
    # Store resolution reads masters; it is not what is being tested, so it is a fixed answer here.
    monkeypatch.setattr(ing, "load_master", lambda *a, **k: None)
    monkeypatch.setattr(ing, "_resolve_store_column",
                        lambda session, source, ids, amounts, dates: ([None] * len(ids), 0, 0, {}))
    return tmp_path / "warehouse"


class _Calls:
    """Counts how many times a builder really ran."""
    def __init__(self, frame, meta=None):
        self.n, self.frame, self.meta = 0, frame, meta or {"k": 1}

    def __call__(self):
        self.n += 1
        return self.frame.copy(), dict(self.meta)


def _file(tmp_path, name="f.bin", content=b"abc"):
    p = tmp_path / name
    p.write_bytes(content)
    return p


FRAME = pd.DataFrame({
    "s": ["a", None, "c"], "n": [1.5, 0.0, 2.25],
    "d": [datetime(2026, 7, 1).date(), datetime(2026, 7, 2).date(), datetime(2026, 7, 3).date()],
    "t": [datetime(2026, 7, 1, 9, 5, 1).time(), datetime(2026, 7, 1, 10, 0, 0).time(), None],
})


# ---------------------------------------------------------------- the cache itself

def test_a_second_read_is_a_hit_and_identical(tmp_path):
    f, root, b = _file(tmp_path), tmp_path / "c", _Calls(FRAME)
    a1, m1, hit1 = parse_cache.load_or_build(root, "src", f, "v1", b)
    a2, m2, hit2 = parse_cache.load_or_build(root, "src", f, "v1", b)
    assert (hit1, hit2, b.n) == (False, True, 1)
    pd.testing.assert_frame_equal(a1, a2, check_dtype=True, check_exact=True)
    assert m2 == {"k": 1}


def test_a_changed_file_a_new_version_or_the_switch_parses_again(tmp_path, monkeypatch):
    f, root, b = _file(tmp_path), tmp_path / "c", _Calls(FRAME)
    parse_cache.load_or_build(root, "src", f, "v1", b)
    # same bytes, new modified time
    st = f.stat(); os.utime(f, (st.st_atime, st.st_mtime + 5))
    assert parse_cache.load_or_build(root, "src", f, "v1", b)[2] is False
    assert parse_cache.load_or_build(root, "src", f, "v1", b)[2] is True
    # a different size
    f.write_bytes(b"abcdef")
    assert parse_cache.load_or_build(root, "src", f, "v1", b)[2] is False
    # a different reader version
    assert parse_cache.load_or_build(root, "src", f, "v2", b)[2] is False
    assert parse_cache.load_or_build(root, "src", f, "v2", b)[2] is True
    # the switch
    monkeypatch.setenv("MOP_PARSE_CACHE", "off")
    n = b.n
    assert parse_cache.load_or_build(root, "src", f, "v2", b)[2] is False and b.n == n + 1


def test_two_files_never_share_an_entry(tmp_path):
    f1, f2 = _file(tmp_path, "a.bin", b"1"), _file(tmp_path, "b.bin", b"2")
    root = tmp_path / "c"
    one = FRAME.copy(); two = FRAME.copy(); two["n"] = [9.0, 9.0, 9.0]
    parse_cache.load_or_build(root, "src", f1, "v", _Calls(one))
    parse_cache.load_or_build(root, "src", f2, "v", _Calls(two))
    got1, _, h1 = parse_cache.load_or_build(root, "src", f1, "v", _Calls(two))
    got2, _, h2 = parse_cache.load_or_build(root, "src", f2, "v", _Calls(one))
    assert h1 and h2 and got1["n"].tolist() == [1.5, 0.0, 2.25] and got2["n"].tolist() == [9.0, 9.0, 9.0]


def test_a_dry_run_writes_nothing(tmp_path):
    f, root = _file(tmp_path), tmp_path / "c"
    parse_cache.load_or_build(root, "src", f, "v", _Calls(FRAME), write=False)
    assert not root.exists()
    assert parse_cache.load_or_build(root, "src", f, "v", _Calls(FRAME))[2] is False


def test_a_damaged_cache_file_is_a_miss_never_a_failure(tmp_path):
    f, root, b = _file(tmp_path), tmp_path / "c", _Calls(FRAME)
    parse_cache.load_or_build(root, "src", f, "v", b)
    pq = next((root / "src").glob("*.parquet"))
    pq.write_bytes(b"not a parquet file")
    got, _, hit = parse_cache.load_or_build(root, "src", f, "v", b)
    assert hit is False and len(got) == 3
    assert parse_cache.load_or_build(root, "src", f, "v", b)[2] is True      # and it healed


def test_an_entry_whose_row_count_disagrees_is_ignored(tmp_path):
    f, root, b = _file(tmp_path), tmp_path / "c", _Calls(FRAME)
    parse_cache.load_or_build(root, "src", f, "v", b)
    js = next((root / "src").glob("*.json"))
    import json
    d = json.loads(js.read_text()); d["rows"] = 99; js.write_text(json.dumps(d))
    assert parse_cache.load_or_build(root, "src", f, "v", b)[2] is False


def test_a_frame_that_parquet_cannot_hold_faithfully_is_not_cached(tmp_path, caplog):
    f, root = _file(tmp_path), tmp_path / "c"
    mixed = pd.DataFrame({"x": ["a", 1, 2.5]})         # a column of mixed types: pyarrow refuses it
    with caplog.at_level(logging.WARNING, logger="mop_reco"):
        got, _, hit = parse_cache.load_or_build(root, "src", f, "v", _Calls(mixed))
    assert hit is False and got["x"].tolist() == ["a", 1, 2.5]      # the caller still gets the cold parse
    assert not list((root / "src").glob("*.json")) if (root / "src").exists() else True
    assert "not cached" in caplog.text


def test_an_empty_parse_is_not_cached(tmp_path):
    f, root = _file(tmp_path), tmp_path / "c"
    parse_cache.load_or_build(root, "src", f, "v", _Calls(FRAME.iloc[0:0]))
    assert not root.exists() or not list((root / "src").glob("*.json"))


# ---------------------------------------------------------------- the readers: cached == cold, to the cell

def _paytm_zip(path: Path, rows: list, extra_fields: int = 0, mtime_shift: int = 0):
    header = ["transaction_id", "order_id", "transaction_date", "status", "transaction_type", "original_mid", "amount",
              "commission", "gst", "payout_id", "utr_no", "settled_amount", "settled_date", "payment_mode",
              "reference_transaction_id"]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(list(r) + [""] * extra_fields)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("_SUCCESS", "")
        z.writestr("part-00000-x.csv", buf.getvalue())
    if mtime_shift:
        st = path.stat(); os.utime(path, (st.st_atime, st.st_mtime + mtime_shift))
    return path


def _prow(tid, when, amount, utr="UTR1", mode="UPI", settled="21-07-2026"):
    return [f"'{tid}'", "'o'", f"'{when}'", "'SUCCESS'", "'ACQUIRING'", "'MID1'", f"'{amount}'", "'1.5'", "'0.27'",
            "'P1'", f"'{utr}'", f"'{amount}'", f"'{settled}'", f"'{mode}'", "''"]


def _paytm_inputs(tmp_path):
    a = _paytm_zip(tmp_path / "a.zip", [_prow("111", "20-07-2026 19:21:19", "100.50"),
                                        _prow("222", "20-07-2026 19:22:00", "50"),
                                        _prow("333", "21-07-2026 08:00:00", "75.25", utr="", settled="")])
    # a second zip: re-exports 222 (more recent file wins), one new row, and ragged rows with 5 extra fields
    b = _paytm_zip(tmp_path / "b.zip", [_prow("222", "20-07-2026 19:22:00", "50"), _prow("444", "22-07-2026 10:00:00", "9", mode="DEBIT_CARD")],
                   extra_fields=5, mtime_shift=60)
    return [a, b]


def _run_paytm(files, session=None):
    df, rep = ing.ingest_paytm(load_config(), session, file_paths=files)
    return df, rep


def _assert_same_ingest(r0, r1):
    pd.testing.assert_frame_equal(r0[0].reset_index(drop=True), r1[0].reset_index(drop=True), check_dtype=True, check_exact=True)
    assert r0[1].rows_read == r1[1].rows_read and r0[1].rows_after_dedupe == r1[1].rows_after_dedupe
    assert r0[1].breakdown == r1[1].breakdown
    assert r0[1].control_total == r1[1].control_total
    assert [(f.path, f.mtime, f.encoding) for f in r0[1].files] == [(f.path, f.mtime, f.encoding) for f in r1[1].files]


def test_paytm_a_cached_read_equals_a_cold_read_and_the_uncached_original(tmp_path, monkeypatch):
    files = _paytm_inputs(tmp_path)
    monkeypatch.setenv("MOP_PARSE_CACHE", "off")
    off = _run_paytm(files)
    monkeypatch.setenv("MOP_PARSE_CACHE", "on")
    cold = _run_paytm(files)
    assert len(list((tmp_path / "warehouse" / "_parse_cache" / "paytm_settlement").glob("*.parquet"))) == 2
    warm = _run_paytm(files)
    _assert_same_ingest(off, cold)
    _assert_same_ingest(off, warm)
    # the ragged rows are still counted when the zip comes from the cache
    assert warm[1].breakdown["ragged_rows"]["more_fields_than_header"] == 2
    assert warm[1].superseded and warm[1].superseded[0]["rows_dropped"] == 1


def test_paytm_a_zip_that_changed_is_read_again(tmp_path):
    files = _paytm_inputs(tmp_path)
    before = _run_paytm(files)
    # the first zip is re-exported with a corrected amount (same name, new content and modified time)
    _paytm_zip(files[0], [_prow("111", "20-07-2026 19:21:19", "999.00"), _prow("333", "21-07-2026 08:00:00", "75.25")], mtime_shift=300)
    after = _run_paytm(files)
    assert before[0].loc[before[0]["transaction_id"] == "111", "amount"].iloc[0] == 100.5
    assert after[0].loc[after[0]["transaction_id"] == "111", "amount"].iloc[0] == 999.0
    assert "222" in after[0]["transaction_id"].tolist()          # still there, from the second zip


def test_paytm_reads_it_from_the_cache_the_second_time(tmp_path, caplog):
    files = _paytm_inputs(tmp_path)
    _run_paytm(files)
    with caplog.at_level(logging.INFO, logger="mop_reco"):
        _run_paytm(files)
    assert caplog.text.count("(parse cache)") == 2


def _axis_xlsx(path: Path, n=5, shift=0):
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["title row"])
    ws.append(ing.AXIS_EDC_REQUIRED_COLUMNS)
    base = datetime(2026, 7, 20)
    for i in range(n):
        ws.append([f"'{900000 + i}", base + timedelta(days=i % 2), "000000", "MIDX", "T1", "VISA", 100.0 + i, 1.0, 0.18,
                   99.0 + i, "UTR" if i % 2 else None, base + timedelta(days=1)])
    wb.save(path)
    if shift:
        st = path.stat(); os.utime(path, (st.st_atime, st.st_mtime + shift))
    return path


def test_axis_edc_a_cached_read_equals_a_cold_read(tmp_path, monkeypatch):
    f = _axis_xlsx(tmp_path / "axis.xlsx")
    run = lambda: ing.ingest_axis_edc(load_config(), None, file_path=f)
    monkeypatch.setenv("MOP_PARSE_CACHE", "off"); off = run()
    monkeypatch.setenv("MOP_PARSE_CACHE", "on"); cold = run(); warm = run()
    assert len(list((tmp_path / "warehouse" / "_parse_cache" / "axis_edc").glob("*.parquet"))) == 1
    for other in (cold, warm):
        pd.testing.assert_frame_equal(off[0].reset_index(drop=True), other[0].reset_index(drop=True), check_dtype=True, check_exact=True)
        assert off[1].breakdown == other[1].breakdown and off[1].control_total == other[1].control_total


def test_axis_edc_a_changed_file_is_read_again(tmp_path):
    f = _axis_xlsx(tmp_path / "axis.xlsx", n=3)
    assert len(ing.ingest_axis_edc(load_config(), None, file_path=f)[0]) == 3
    _axis_xlsx(f, n=7, shift=120)
    assert len(ing.ingest_axis_edc(load_config(), None, file_path=f)[0]) == 7


def _bajaj_xlsx(path: Path, n=4, shift=0):
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(ing.BAJAJ_REQUIRED_COLUMNS)
    for i in range(n):
        ws.append([f"BJ{i}", f"2{i}-07-2026 21:5{i}:01", 100.0 + i, "Success" if i % 2 else "SUCCESS", "TID1", "BFL1", "UPI", 99.0, 1.0])
    wb.save(path)
    if shift:
        st = path.stat(); os.utime(path, (st.st_atime, st.st_mtime + shift))
    return path


def test_bajaj_a_cached_read_equals_a_cold_read(tmp_path, monkeypatch):
    f = _bajaj_xlsx(tmp_path / "bajaj.xlsx")
    run = lambda: ing.ingest_bajaj(load_config(), None, file_path=f)
    monkeypatch.setenv("MOP_PARSE_CACHE", "off"); off = run()
    monkeypatch.setenv("MOP_PARSE_CACHE", "on"); cold = run(); warm = run()
    assert len(list((tmp_path / "warehouse" / "_parse_cache" / "bajaj").glob("*.parquet"))) == 1
    for other in (cold, warm):
        pd.testing.assert_frame_equal(off[0].reset_index(drop=True), other[0].reset_index(drop=True), check_dtype=True, check_exact=True)


def test_the_cache_is_not_written_inside_a_dry_run(tmp_path):
    f = _axis_xlsx(tmp_path / "axis.xlsx")
    with ing.dry_run():
        ing.ingest_axis_edc(load_config(), None, file_path=f)
    assert not (tmp_path / "warehouse" / "_parse_cache").exists()
