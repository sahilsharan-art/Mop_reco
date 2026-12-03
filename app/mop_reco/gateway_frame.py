"""The gateway-row builder behind the MDR drill-down (moved out of app/api_v2_drill.py, 2026-12-03, so the engines can use it).

Every settled gateway transaction of a period as ONE frame: gateway, channel, mode, store, business_date, gross, mdr, gst, net (+ txn_id).
`gateway_agg` stores its per-day totals once per run; `api_v2_drill` keeps the live path for an older run that has no stored rows.
Nothing in here is a new rule: it was `api_v2_drill.gateway_frame` unchanged (apart from the `store` / `include_other` keywords).
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import mop_matrix
from . import store_sheet_source as source
from .db import R1BillLine

UNMAPPED = "(unmapped)"
CARD_PAYTM_MODES = {"DEBIT_CARD", "CREDIT_CARD", "VC", "MC", "MD", "RC"}


def _dates(lo: date, hi: date) -> set:
    return {d.isoformat() for d in pd.date_range(lo, hi).date}


def _files(name: str, dates: set) -> list:
    folder = source.WAREHOUSE / name
    if not folder.exists():
        return []
    return [p for p in sorted(folder.glob("*.parquet")) if not p.stem.startswith("_") and p.stem in dates]


def _num(series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def _store(series) -> pd.Series:
    return series.fillna("").astype(str).str.strip().replace("", UNMAPPED)


def _store_mask(table: "pa.Table", store: str):
    """Arrow twin of `_store(...) == store`: a null, blank or whitespace-only store is the label UNMAPPED, any other store is its whitespace-stripped value."""
    stripped = pc.utf8_trim_whitespace(pc.fill_null(pc.cast(table["store"], pa.string()), ""))
    if store == UNMAPPED:
        return pc.or_(pc.equal(stripped, ""), pc.equal(stripped, UNMAPPED))
    return pc.equal(stripped, store)


def _read_store(path, columns, store: str) -> pd.DataFrame:
    """One warehouse partition narrowed to a store BEFORE it becomes a pandas frame (a partition holds every store; converting it whole is what made
    the per-store transaction list take seconds)."""
    cols = list(columns) if "store" in columns else list(columns) + ["store"]
    table = pq.read_table(path, columns=cols)
    return table.filter(_store_mask(table, store)).select(list(columns)).to_pandas()



# ---------------------------------------------------------------------------------------------------------------------- gateway rows
def _bajaj_modes(session, run_id: int, ids=None) -> dict:
    """Bajaj's own file cannot say UPI or card (CLAUDE.md 6.2 / mop_matrix.classify_digital_mode): the matched bill's MOP does.
    Looked up by the transaction ids the period holds (the matched-transaction index answers it); a whole-table scan of the bill lines takes minutes."""
    ids = sorted({str(i) for i in (list(ids) if ids is not None else [])})
    out = {}
    for start in range(0, len(ids), 5000):
        rows = (session.query(R1BillLine.matched_txn_ref, R1BillLine.mop)
                .filter(R1BillLine.run_id == run_id, R1BillLine.matched_gateway == "bajaj", R1BillLine.matched_txn_ref.in_(ids[start:start + 5000])).all())
        out.update({str(ref): mop_matrix.classify_digital_mode("bajaj", None, mop) for ref, mop in rows})
    return out


def gateway_frame(session, run_id: int, lo: date, hi: date, with_ids: bool, store: str | None = None, include_other: bool = False) -> tuple:
    """Every settled gateway transaction of the period as ONE frame: gateway, channel, mode, store, business_date, gross, mdr, gst, net (+ txn_id).
    Returns (frame, notes).

    `store` (Task 4a / 4b): when given, only that store's rows are read from each partition (an arrow filter before the pandas conversion) and the final
    frame is narrowed again as a safety net. The NOTES of a store-scoped call then describe that store's rows only; without a store they describe the period.
    `include_other`: keep the Paytm rows whose payment mode is neither UPI nor card (channel "Paytm other", mode "other") in the frame; the
    default drops them, as every existing caller expects. The notes are the same either way."""
    dates = _dates(lo, hi)
    parts, notes = [], []

    def read(name, columns):
        files = _files(name, dates)
        if not files:
            return pd.DataFrame(columns=columns)
        if store is None:
            return pd.concat([pd.read_parquet(p, columns=columns) for p in files], ignore_index=True)
        return pd.concat([_read_store(p, columns, store) for p in files], ignore_index=True)

    pcols = ["business_date", "store", "status", "transaction_type", "payment_mode", "amount", "commission", "gst", "settled_amount"]
    if with_ids:
        pcols.append("transaction_id")
    paytm = read("paytm_settlement", pcols)
    if len(paytm):
        paytm = paytm[(paytm["status"].astype(str).str.upper() == "SUCCESS") & (paytm["transaction_type"].astype(str).str.upper() == "ACQUIRING")]
        pm = paytm["payment_mode"].astype(str).str.upper()
        mode = pm.map(lambda m: "upi" if m == "UPI" else "card" if m in CARD_PAYTM_MODES else "other")
        if int((mode == "other").sum()):
            notes.append(f"{int((mode == 'other').sum()):,} Paytm transaction(s) of Rs {float(_num(paytm.loc[mode == 'other', 'amount']).sum()):,.2f} have a payment mode "
                         "that is neither UPI nor card; they are in no figure here.")
        out = pd.DataFrame({"gateway": "paytm", "channel": mode.map({"upi": "Paytm UPI", "card": "Paytm card"}).fillna("Paytm other"), "mode": mode,
                            "store": _store(paytm["store"]), "business_date": paytm["business_date"].astype(str),
                            "gross": _num(paytm["amount"]), "mdr": _num(paytm["commission"]), "gst": _num(paytm["gst"]), "net": _num(paytm["settled_amount"])})
        if with_ids:
            out["txn_id"] = paytm["transaction_id"].astype(str)
        parts.append(out if include_other else out[out["mode"] != "other"])

    acols = ["business_date", "store", "GROSS_AMT", "MDR", "GST", "NET_AMT"] + (["RRN"] if with_ids else [])
    axis = read("axis_edc", acols)
    if len(axis):
        out = pd.DataFrame({"gateway": "axis", "channel": "Axis EDC", "mode": "card", "store": _store(axis["store"]),
                            "business_date": axis["business_date"].astype(str), "gross": _num(axis["GROSS_AMT"]), "mdr": _num(axis["MDR"]),
                            "gst": _num(axis["GST"]), "net": _num(axis["NET_AMT"])})
        if with_ids:
            out["txn_id"] = axis["RRN"].astype(str)
        parts.append(out)

    bcols = ["business_date", "store", "Transaction Id", "Transaction Amount", "Transaction Status", "Total MDR", "Net Amount"]
    bajaj = read("bajaj", bcols)
    if len(bajaj):
        bajaj = bajaj[bajaj["Transaction Status"].astype(str).str.upper() == "SUCCESS"]
        ids = bajaj["Transaction Id"].astype(str)
        modes = _bajaj_modes(session, run_id, ids)
        mode = ids.map(lambda i: modes.get(i, "unclassified"))
        mode = mode.where(mode.isin(["upi", "card"]), "unclassified")
        if int((mode == "unclassified").sum()):
            notes.append(f"{int((mode == 'unclassified').sum()):,} Bajaj transaction(s) of Rs {float(_num(bajaj.loc[mode == 'unclassified', 'Transaction Amount']).sum()):,.2f} "
                         "have no matched bill, and Bajaj's own file cannot tell UPI from card; they appear only in Total digital, as 'unclassified'.")
        out = pd.DataFrame({"gateway": "bajaj", "channel": mode.map({"upi": "Bajaj UPI", "card": "Bajaj card"}).fillna("Bajaj"), "mode": mode,
                            "store": _store(bajaj["store"]), "business_date": bajaj["business_date"].astype(str),
                            "gross": _num(bajaj["Transaction Amount"]), "mdr": _num(bajaj["Total MDR"]), "gst": 0.0, "net": _num(bajaj["Net Amount"])})
        if with_ids:
            out["txn_id"] = ids
        parts.append(out)
        notes.append("Bajaj reports one MDR figure and no separate GST.")
    frame = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["gateway", "channel", "mode", "store", "business_date", "gross", "mdr", "gst", "net"])
    if store is not None:
        frame = frame[frame["store"] == store].reset_index(drop=True)
    return frame, notes


def _mode_filter(frame: pd.DataFrame, mode: str) -> pd.DataFrame:
    if mode == "digital":
        return frame
    return frame[frame["mode"] == mode]


def transactions_page(session, run_id: int, lo: date, hi: date, store: str, mode: str, limit: int) -> pd.DataFrame:
    """The first `limit` transactions of one store and mode in [lo, hi], newest first: business_date descending, then gateway and transaction id ascending
    (the order of the V2 "MDR transactions" list). Dates are read one at a time from the newest and the walk stops as soon as `limit` rows are in hand,
    always finishing the date it is on, so the cut never splits a date's rows out of order."""
    wanted = _dates(lo, hi)
    days = sorted({p.stem for name in ("paytm_settlement", "axis_edc", "bajaj") for p in _files(name, wanted)}, reverse=True)
    kept, have = [], 0
    for day in days:
        d = date.fromisoformat(day)
        frame, _ = gateway_frame(session, run_id, d, d, True, store=store)
        frame = _mode_filter(frame, mode)
        if frame.empty:
            continue
        kept.append(frame.sort_values(["gateway", "txn_id"], ascending=True))
        have += len(frame)
        if have >= limit:
            break
    if not kept:
        return pd.DataFrame(columns=["gateway", "channel", "mode", "store", "business_date", "gross", "mdr", "gst", "net", "txn_id"])
    return pd.concat(kept, ignore_index=True).head(limit)
