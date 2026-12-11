"""V2 Total sale basis (2026-12-07, on instruction): Total sale = Total digital + Total cash.

The Streamlit matrix (`store_sheet_source.mop_particulars_matrix`, CLAUDE.md 6.9c-ii) adds Gift voucher redeemed, Credit note received and Credit note
issued INTO Total sale. The operator wants them OUT of it - the store-wise sheet (column C = D + E) never carried them either - and shown as a
bifurcation behind the Total sale figure instead. This module restates a finished `ParticularsMatrix` on that basis; it changes nothing in the engine, so
the older dashboard keeps its own definition and the stored aggregates are untouched.

Pure: no database, no Streamlit (CLAUDE.md section 8). Its own module so the dashboard process never holds a changed copy of one it has loaded (9a).
"""

from __future__ import annotations

import dataclasses

TOLERANCE = 0.0
EXCLUDED = ("gift_voucher_redeemed", "credit_note_received", "credit_note_issued")
FORMULA = "Total sale = Total digital + Total cash"
EXCLUDED_NOTE = "Gift voucher redeemed, credit note received and credit note issued are not part of Total sale; they are shown beside it."
_REPLACED_CONTROLS = ("Total digital + Total cash + Gift Voucher", "Total sale: Sale")


def restate(matrix):
    """A copy of `matrix` with Total sale = digital + cash. Collected is digital collected + cash collected (a gift voucher is no longer in the sale, so
    its self-collection no longer is either), Receivable = Sale - Collected, and every share (%) is taken against the new Total sale. The three excluded
    figures stay on the object as memo figures."""
    digital, cash = matrix.total_digital, matrix.total_cash
    sale = digital.sale + cash.sale
    collected = digital.collected + cash.collected
    total = dataclasses.replace(matrix.total_sale, sale=sale, collected=collected, receivable=sale - collected, pct=None)

    def share(col):
        return dataclasses.replace(col, pct=round(col.sale / sale * 100, 1) if sale else None)

    controls = [c for c in matrix.controls if not str(c[0]).startswith(_REPLACED_CONTROLS)]
    parts = matrix.upi.sale + matrix.card.sale + cash.sale          # UPI + Card + Cash: independent of the Total digital column
    controls.insert(0, ("UPI + Card + Total cash = Total sale", abs(parts - total.sale) <= TOLERANCE,
                        f"got {parts:,.2f}, Total sale is {total.sale:,.2f}, difference {parts - total.sale:,.2f}"))
    controls.append(("Total sale: Sale − Collected = Receivable", abs((total.sale - total.collected) - total.receivable) <= TOLERANCE,
                     f"Sale {total.sale:,.2f} − Collected {total.collected:,.2f} = {total.sale - total.collected:,.2f}, Receivable shows {total.receivable:,.2f}"))
    return dataclasses.replace(matrix, total_sale=total, upi=share(matrix.upi), card=share(matrix.card), total_digital=share(digital),
                               total_cash=share(cash), controls=controls)


def bifurcation(total: dict) -> dict:
    """The lines behind Total sale from the date-wise totals (`digital`, `cash`, `gift_voucher`, `credit_note_received`, `credit_note_issued`):
    what is added into it and what is shown beside it and not added."""
    digital, cash = float(total.get("digital", 0) or 0), float(total.get("cash", 0) or 0)
    return {
        "formula": FORMULA,
        "included": [{"key": "digital", "label": "Total digital", "amount": digital}, {"key": "cash", "label": "Total cash", "amount": cash}],
        "total": digital + cash,
        "excluded": [{"key": k, "label": lab, "amount": float(total.get(k, 0) or 0)} for k, lab in
                     (("gift_voucher", "Gift voucher redeemed"), ("credit_note_received", "Credit note received"), ("credit_note_issued", "Credit note issued"))],
        "note": EXCLUDED_NOTE,
    }
