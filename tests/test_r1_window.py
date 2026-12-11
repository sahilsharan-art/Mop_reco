"""A WINDOW run (CLAUDE.md 6.59) matches only the last N days and carries the earlier lines forward.

The proof: over the crowded synthetic worlds of test_r1_chunked, run everything once (the FULL run), then run only the
later dates with the earlier matched lines passed as `carried` - every window line, and every unmapped transaction,
must come out exactly as in the full run.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from mop_reco import r1_chunked as chunked  # noqa: E402
from test_r1_chunked import _norm, make_world, write_warehouse  # noqa: E402


def _run(root, bills, paytm, axis, bajaj, carried=None, chunk_rows=0):
    bill_files, pool_files = write_warehouse(root, bills, paytm, axis, bajaj)
    frames = {}
    res = chunked.run_r1_chunked(bill_files, pool_files, on_day=lambda d, f: frames.update({d: f}),
                                 work_dir=root / "work", chunk_rows=chunk_rows, carried=carried)
    out = pd.concat(frames.values(), ignore_index=True) if frames else pd.DataFrame()
    return res, out


def _txn_rows(df):
    return sorted((str(r.gateway), str(_norm(r.txn_ref)), str(r.business_date),
                   "nan" if pd.isna(r.amount) else repr(float(r.amount)), str(_norm(r.store)))
                  for r in df.itertuples())


@pytest.mark.parametrize("window_days", [2, 3])
@pytest.mark.parametrize("seed", range(25))
def test_window_run_with_carried_lines_equals_the_full_run(tmp_path, seed, window_days):
    bills, paytm, axis, bajaj = make_world(seed)
    full_res, full = _run(tmp_path / "full", bills, paytm, axis, bajaj)

    dates = sorted(bills["business_date"].unique())
    cut = dates[-window_days]
    early = full[full["business_date"] < cut]
    late_bills = bills[bills["business_date"] >= cut]
    def carry(r):
        if r.match_tier == "Tier 1":
            return (r.matched_gateway, r.matched_txn_ref, float(r.amount), None, None)
        return (r.matched_gateway, r.matched_txn_ref, float(r.amount), str(r.business_date), _norm(r.store))
    carried = [carry(r) for r in early.itertuples() if r.matched]

    win_res, win = _run(tmp_path / "win", late_bills, paytm, axis, bajaj, carried=carried)

    cols = ["matched", "match_tier", "matched_gateway", "matched_txn_ref", "matched_payment_mode", "status"]
    a = full[full["business_date"] >= cut].set_index("bill_no")
    b = win.set_index("bill_no")
    assert set(a.index) == set(b.index)
    for c in cols:
        for bill in a.index:
            assert _norm(a.at[bill, c]) == _norm(b.at[bill, c]), (seed, c, bill)
    assert _txn_rows(full_res.unmapped_txns) == _txn_rows(win_res.unmapped_txns), seed
    assert win_res.carried_marked <= len(carried)


def test_no_carried_argument_changes_nothing(tmp_path):
    bills, paytm, axis, bajaj = make_world(3)
    a_res, a = _run(tmp_path / "a", bills, paytm, axis, bajaj)
    b_res, b = _run(tmp_path / "b", bills, paytm, axis, bajaj, carried=[])
    assert b_res.carried_marked == 0
    assert a_res.summary == b_res.summary
