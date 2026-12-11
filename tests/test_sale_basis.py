"""V2 Total sale basis (2026-12-07): Total sale = Total digital + Total cash; gift voucher and credit notes are memo figures."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from mop_reco import sale_basis
from mop_reco.store_sheet_source import MatrixColumn, ParticularsMatrix


def _matrix():
    return ParticularsMatrix(
        total_sale=MatrixColumn(1_000_000 + 300 + 50 - 20, 990_000 + 300, 10_330 - 300 + 50 - 20 - 300 + 300),   # the old basis: includes GV and credit notes
        upi=MatrixColumn(600_000, 590_000, 10_000, 59.0), card=MatrixColumn(100_000, 100_000, 0, 10.0),
        total_digital=MatrixColumn(700_000, 690_000, 10_000, 70.0), total_cash=MatrixColumn(300_000, 300_000, 0, 30.0),
        gift_voucher_redeemed=300.0, credit_note_received=50.0, credit_note_issued=-20.0,
        controls=[("Total digital + Total cash + Gift Voucher Redeemed + Credit Note Received + Credit Note Issued = Total sale", True, "x"),
                  ("UPI + Card = Total digital", True, "y"), ("Total sale: Sale − Collected = Receivable", True, "z")])


def test_total_sale_is_digital_plus_cash_and_the_excluded_figures_stay_as_memo():
    m = sale_basis.restate(_matrix())
    assert m.total_sale.sale == 1_000_000 and m.total_sale.collected == 990_000 and m.total_sale.receivable == 10_000
    assert (m.gift_voucher_redeemed, m.credit_note_received, m.credit_note_issued) == (300.0, 50.0, -20.0)


def test_shares_are_taken_against_the_new_total_and_the_original_is_not_changed():
    original = _matrix()
    m = sale_basis.restate(original)
    assert (m.upi.pct, m.card.pct, m.total_digital.pct, m.total_cash.pct) == (60.0, 10.0, 70.0, 30.0)
    assert original.total_sale.sale == 1_000_330 and original.upi.pct == 59.0       # the engine's own object is untouched


def test_controls_are_restated_and_hold():
    names = [c[0] for c in sale_basis.restate(_matrix()).controls]
    assert "UPI + Card + Total cash = Total sale" in names and "UPI + Card = Total digital" in names
    assert not any("Gift Voucher Redeemed + Credit Note" in n for n in names) and names.count("Total sale: Sale − Collected = Receivable") == 1
    assert all(c[1] for c in sale_basis.restate(_matrix()).controls)


def test_an_empty_period_gives_zero_shares_not_a_division_error():
    m = sale_basis.restate(ParticularsMatrix())
    assert m.total_sale.sale == 0 and m.upi.pct is None


def test_bifurcation_adds_only_digital_and_cash():
    b = sale_basis.bifurcation({"digital": 2.0, "cash": 3.0, "gift_voucher": 7.0, "credit_note_received": 1.0, "credit_note_issued": -1.0})
    assert b["total"] == 5.0 and [x["label"] for x in b["excluded"]] == ["Gift voucher redeemed", "Credit note received", "Credit note issued"]
    assert pytest.approx(sum(x["amount"] for x in b["excluded"])) == 7.0
