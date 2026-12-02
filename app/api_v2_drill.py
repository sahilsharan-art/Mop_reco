"""Click-through breakdowns behind the Summary amounts (2026-12-02), for the V2 screens.

SALE      Total sale  ->  date-wise  ->  store-wise (one date)  ->  bill-wise (one store, one date)
GATEWAY   Card / UPI / Total digital  ->  store-wise top users with MDR charges  ->  that store's transactions

Nothing here is a new rule. Every figure comes from the tables and files the engine already wrote:
* sale: `mop_day_agg` - the very table the Summary matrix reads - so the date-wise rows add up to the matrix's Total sale and the page says so
  (a disagreement is shown, never hidden); bills and bill lines from the POS warehouse partition of one date; match status from `r1_bill_lines`
  and the active manual matches.
* MDR: the gateways' own settlement columns - Paytm commission / gst / settled_amount, Axis MDR / GST / NET_AMT, Bajaj Total MDR / Net Amount -
  summed per store over the period. The GST shown is what the gateway reported, never an assumed 18%. Bajaj reports one MDR figure and no GST.
  The gross here is what the gateways settled, so it is not the POS card sale of the matrix (which counts bills): both are shown and labelled.
* An unmapped store is named "(unmapped)", a Paytm payment mode that is neither UPI nor card and a Bajaj row whose bill cannot be found are
  counted and reported in `notes`, never folded into UPI or card (CLAUDE.md rule 5).
Read-only: no endpoint here writes anything.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import date

import pandas as pd
from fastapi import Depends, HTTPException, Query
from sqlalchemy import func

from mop_reco import manual_match as mm
from mop_reco import mop_matrix
from mop_reco import store_scope
from mop_reco import store_sheet_source as source
from mop_reco.db import ManualMatch, MopDayAgg, R1BillLine

UNMAPPED = "(unmapped)"
CARD_PAYTM_MODES = {"DEBIT_CARD", "CREDIT_CARD", "VC", "MC", "MD", "RC"}
OTHER_BUCKETS = ("gift_voucher", "credit_note_issued", "credit_note_received")
MAX_TXN_ROWS = 20000
CACHE_SECONDS = 300


def _dates(lo: date, hi: date) -> set:
    return {d.isoformat() for d in pd.date_range(lo, hi).date}


def _files(name: str, dates: set) -> list:
    folder = source.WAREHOUSE / name
    if not folder.exists():
        return []
    return [p for p in sorted(folder.glob("*.parquet")) if not p.stem.startswith("_") and p.stem in dates]


def _fingerprint(name: str, dates: set) -> tuple:
    files = _files(name, dates)
    return (len(files), max((os.stat(p).st_mtime for p in files), default=0.0))


class _Cache:
    """A tiny time-limited cache: the MDR totals read a month of gateway files (seconds), the same click again must not."""

    def __init__(self):
        self.items, self.lock = {}, threading.Lock()

    def get(self, key, build):
        now = time.monotonic()
        with self.lock:
            hit = self.items.get(key)
            if hit and now - hit[0] < CACHE_SECONDS:
                return hit[1]
        value = build()
        with self.lock:
            self.items = {k: v for k, v in self.items.items() if now - v[0] < CACHE_SECONDS}
            self.items[key] = (now, value)
        return value


_cache = _Cache()


def _num(series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def _store(series) -> pd.Series:
    return series.fillna("").astype(str).str.strip().replace("", UNMAPPED)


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


def gateway_frame(session, run_id: int, lo: date, hi: date, with_ids: bool) -> tuple:
    """Every settled gateway transaction of the period as ONE frame: gateway, channel, mode, store, business_date, gross, mdr, gst, net (+ txn_id).
    Returns (frame, notes)."""
    dates = _dates(lo, hi)
    parts, notes = [], []

    def read(name, columns):
        files = _files(name, dates)
        if not files:
            return pd.DataFrame(columns=columns)
        return pd.concat([pd.read_parquet(p, columns=columns) for p in files], ignore_index=True)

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
        parts.append(out[out["mode"] != "other"])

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
    return frame, notes


def _mode_filter(frame: pd.DataFrame, mode: str) -> pd.DataFrame:
    if mode == "digital":
        return frame
    return frame[frame["mode"] == mode]


def summary_of(table: pd.DataFrame) -> dict:
    gross, mdr, gst, net = (float(table[c].sum()) for c in ("gross", "mdr", "gst", "net"))
    return {"gross": gross, "mdr": mdr, "gst": gst, "mdr_plus_gst": mdr + gst, "net": net, "stores": int(len(table)),
            "transactions": int(table["transactions"].sum()) if len(table) else 0, "mdr_pct": (mdr / gross * 100) if gross else 0.0}


def register(app, *, db, signed_in, cfg, clean, prefix, period):
    # ---------------------------------------------------------------------------------------------------------- sale: date-wise
    def sale_rows(s, run_id, lo, hi, scope, by_date=None, by_store=False):
        """mop_day_agg grouped by date (or by store of one date), split by bucket. Rows are (date, store-or-None, bucket, sum) so the same
        pivot reads both; the store column is only selected when it is grouped (PostgreSQL refuses an ungrouped column that SQLite tolerates)."""
        cols = [MopDayAgg.business_date] + ([MopDayAgg.store] if by_store else []) + [MopDayAgg.bucket]
        q = s.query(*cols, func.sum(MopDayAgg.sale)).filter(
            MopDayAgg.run_id == run_id, MopDayAgg.business_date >= lo.isoformat(), MopDayAgg.business_date <= hi.isoformat())
        if by_date:
            q = q.filter(MopDayAgg.business_date == by_date)
        if scope:
            q = q.filter(store_scope.clause(MopDayAgg.store, scope))
        out = []
        for row in q.group_by(*cols).all():
            if by_store:
                out.append(row)
            else:
                bd, bucket, total = row
                out.append((bd, None, bucket, total))
        return out

    def pivot(rows, key_index):
        out = {}
        for r in rows:
            key, bucket, value = r[key_index], r[2], float(r[3] or 0)
            row = out.setdefault(key, {"digital": 0.0, "cash": 0.0, "other": 0.0, "gift_voucher": 0.0, "credit_note_issued": 0.0, "credit_note_received": 0.0})
            if bucket in ("digital", "cash"):
                row[bucket] += value
            else:
                row["other"] += value
                if bucket in row:
                    row[bucket] += value
        for row in out.values():
            row["total"] = row["digital"] + row["cash"] + row["other"]
        return out

    bill_count_cache = {}
    bill_lock = threading.Lock()

    def bill_counts(business_date: str) -> dict:
        """{store: distinct bills} of one date's POS partition, cached per partition file and modified time."""
        f = source.WAREHOUSE / "pos_bill_wise" / f"{business_date}.parquet"
        if not f.exists():
            return {}
        stamp = os.stat(f).st_mtime
        with bill_lock:
            hit = bill_count_cache.get(business_date)
            if hit and hit[0] == stamp:
                return hit[1]
        frame = pd.read_parquet(f, columns=["store", "bill_no", "in_sale_universe"])
        frame = frame[frame["in_sale_universe"].fillna(False).astype(bool) & frame["bill_no"].notna()]
        counts = {str(k): int(v) for k, v in frame.groupby("store")["bill_no"].nunique().items()}
        with bill_lock:
            bill_count_cache[business_date] = (stamp, counts)
        return counts

    @app.get(prefix + "/drill/sale/dates")
    def sale_dates(p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        run, lo, hi, st = p
        per = pivot(sale_rows(s, run.id, lo, hi, st), 0)
        rows = []
        for d in sorted(per, reverse=True):
            counts = bill_counts(d)
            bills = sum(v for k, v in counts.items() if store_scope.contains(st, k))
            rows.append({"business_date": d, "bills": bills, **per[d]})
        total = {k: sum(r[k] for r in rows) for k in ("digital", "cash", "other", "total", "gift_voucher", "credit_note_issued", "credit_note_received")}
        return clean({"rows": rows, "total": total, "dates": len(rows),
                      "formula": "Total sale = Total digital + Total cash + Gift voucher + Credit note received + Credit note issued"})

    @app.get(prefix + "/drill/sale/stores")
    def sale_stores(business_date: date, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        run, lo, hi, st = p
        d = business_date.isoformat()
        per = pivot(sale_rows(s, run.id, business_date, business_date, st, by_date=d, by_store=True), 1)
        counts = bill_counts(d)
        day_total = sum(v["total"] for v in per.values())
        rows = [{"store": k, "bills": counts.get(k, 0), **v, "share_pct": (v["total"] / day_total * 100) if day_total else 0.0} for k, v in per.items()]
        rows.sort(key=lambda r: (-r["total"], r["store"]))
        total = {k: sum(r[k] for r in rows) for k in ("bills", "digital", "cash", "other", "total", "gift_voucher", "credit_note_issued", "credit_note_received")}
        return clean({"business_date": d, "rows": rows, "total": total})

    # ---------------------------------------------------------------------------------------------------------- sale: bill-wise
    @app.get(prefix + "/drill/sale/bills")
    def sale_bills(business_date: date, target_store: str = Query(min_length=1, max_length=100), bucket: str = "", p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        run, lo, hi, st = p
        if not store_scope.contains(st, target_store):
            raise HTTPException(409, "That store is outside the store filter you have chosen.")
        d = business_date.isoformat()
        f = source.WAREHOUSE / "pos_bill_wise" / f"{d}.parquet"
        if not f.exists():
            raise HTTPException(409, f"No POS bill data is stored for {business_date:%d/%m/%Y}.")
        cols = ["bill_no", "site_ref", "store", "mop", "mop_class", "amount", "created_by", "bill_time", "in_sale_universe", "paytm_ref", "axis_ref", "bajaj_ref", "line_seq"]
        pos = pd.read_parquet(f, columns=cols)
        pos = pos[(pos["store"] == target_store) & pos["in_sale_universe"].fillna(False).astype(bool) & pos["bill_no"].notna()].copy()
        if bucket:
            buckets = mop_matrix.load_mop_buckets(cfg())
            pos = pos[pos["mop"].map(lambda m: buckets.get(str(m)) == bucket)]
        lines = (s.query(R1BillLine.bill_no, R1BillLine.line_seq, R1BillLine.matched, R1BillLine.matched_gateway, R1BillLine.payment_mode, R1BillLine.matched_txn_ref)
                 .filter(R1BillLine.run_id == run.id, R1BillLine.business_date == d, R1BillLine.store == target_store).all())
        matched = {(str(b), int(q or 0)): (bool(m), g, pm, ref) for b, q, m, g, pm, ref in lines}
        manual = {str(r[0]) for r in s.query(ManualMatch.bill_no).filter(ManualMatch.lifecycle == "active", ManualMatch.bill_no.in_(list(pos["bill_no"].astype(str).unique()))).all()} if len(pos) else set()
        out = []
        for r in pos.itertuples(index=False):
            key = (str(r.bill_no), int(r.line_seq or 0))
            cls = str(r.mop_class or "")
            ref = next((x for x in (r.paytm_ref, r.axis_ref, r.bajaj_ref) if isinstance(x, str) and x.strip()), "")
            if cls == "cash":
                channel, status = "cash", "Cash"
            elif cls in ("digital", "digital_noref"):
                hit = matched.get(key)
                if hit and hit[0]:
                    channel = mop_matrix.classify_digital_mode(hit[1], hit[2], r.mop)
                    status = "Matched"
                elif str(r.bill_no) in manual:
                    channel, status = mop_matrix.PROVISIONAL_DIGITAL_MODE, "Matched manually"
                else:
                    channel, status = mop_matrix.PROVISIONAL_DIGITAL_MODE, "Not matched"
                if channel not in ("upi", "card"):
                    channel = "other"
            else:
                channel, status = "other", "Not settled by a gateway"
            bt = r.bill_time
            out.append({"bill_no": str(r.bill_no), "site_ref": r.site_ref, "bill_time": None if pd.isna(bt) else str(bt), "mop": r.mop, "created_by": r.created_by,
                        "reference": ref, "status": status, "channel": channel, "amount": float(r.amount or 0)})
        out.sort(key=lambda r: (r["bill_time"] or "", r["bill_no"]))
        return clean({"business_date": d, "store": target_store, "rows": out, "total": float(sum(r["amount"] for r in out)),
                      "note": "A digital bill with no matched transaction is shown as UPI until it is matched (the provisional rule of the matrix)."})

    # ---------------------------------------------------------------------------------------------------------- gateway: MDR
    def settled(s, run, lo, hi, with_ids=False):
        key = ("g", run.id, lo, hi, with_ids, _fingerprint("paytm_settlement", _dates(lo, hi)), _fingerprint("axis_edc", _dates(lo, hi)),
               _fingerprint("bajaj", _dates(lo, hi)))
        return _cache.get(key, lambda: gateway_frame(s, run.id, lo, hi, with_ids))

    def aggregated(s, run, lo, hi):
        """Store x gateway-channel totals (no transaction ids): small, so it is cached whole and the store filter is applied on top."""
        dates = _dates(lo, hi)
        key = ("agg", run.id, lo, hi, _fingerprint("paytm_settlement", dates), _fingerprint("axis_edc", dates), _fingerprint("bajaj", dates))

        def build():
            frame, notes = gateway_frame(s, run.id, lo, hi, False)
            if frame.empty:
                return frame, notes
            small = frame.groupby(["store", "channel", "mode", "gateway"], as_index=False).agg(
                transactions=("gross", "size"), gross=("gross", "sum"), mdr=("mdr", "sum"), gst=("gst", "sum"), net=("net", "sum"))
            return small, notes
        return _cache.get(key, build)

    def table_from_small(small: pd.DataFrame, mode: str) -> pd.DataFrame:
        small = small if mode == "digital" else small[small["mode"] == mode]
        if small.empty:
            return pd.DataFrame(columns=["store", "transactions", "channels", "gross", "mdr_pct", "mdr", "gst", "net"])
        g = small.groupby("store")
        out = g.agg(transactions=("transactions", "sum"), gross=("gross", "sum"), mdr=("mdr", "sum"), gst=("gst", "sum"), net=("net", "sum")).reset_index()
        out["channels"] = out["store"].map(g["channel"].agg(lambda x: ", ".join(sorted(set(x)))))
        out["mdr_pct"] = (out["mdr"] / out["gross"].where(out["gross"] != 0) * 100).fillna(0.0)
        if mode == "digital":
            for m in ("upi", "card"):
                out[f"{m}_gross"] = out["store"].map(small[small["mode"] == m].groupby("store")["gross"].sum()).fillna(0.0)
        return out.sort_values(["gross", "store"], ascending=[False, True]).reset_index(drop=True)

    def check_mode(mode):
        if mode not in ("card", "upi", "digital"):
            raise HTTPException(422, "mode must be card, upi or digital.")

    @app.get(prefix + "/drill/mdr")
    def mdr(mode: str, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        check_mode(mode)
        run, lo, hi, st = p
        small, notes = aggregated(s, run, lo, hi)
        if len(small) and st:
            small = small[store_scope.mask(small["store"], st)]
        table = table_from_small(small, mode) if len(small) else table_from_small(pd.DataFrame(columns=["store", "channel", "mode", "gateway", "transactions", "gross", "mdr", "gst", "net"]), mode)
        return clean({"mode": mode, "summary": summary_of(table), "rows": table.to_dict("records"), "notes": notes,
                      "basis": "Gateway settlement files: the amount each gateway settled and the MDR and GST it reported. This is the gateway's gross, "
                               "not the POS bill sale of the Summary matrix."})

    @app.get(prefix + "/drill/mdr/transactions")
    def mdr_transactions(mode: str, target_store: str = Query(min_length=1, max_length=100), p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        check_mode(mode)
        run, lo, hi, st = p
        if not store_scope.contains(st, target_store):
            raise HTTPException(409, "That store is outside the store filter you have chosen.")
        key = ("tx", run.id, lo, hi, target_store, mode, _fingerprint("paytm_settlement", _dates(lo, hi)), _fingerprint("axis_edc", _dates(lo, hi)), _fingerprint("bajaj", _dates(lo, hi)))

        def build():
            frame, notes = gateway_frame(s, run.id, lo, hi, True)
            frame = _mode_filter(frame[frame["store"] == target_store], mode).sort_values(["business_date", "gateway", "txn_id"], ascending=[False, True, True])
            return frame, notes
        frame, _ = _cache.get(key, build)
        total = len(frame)
        shown = frame.head(MAX_TXN_ROWS)
        return clean({"store": target_store, "mode": mode, "total": total, "truncated": total > MAX_TXN_ROWS,
                      "summary": summary_of(table_from_small(frame.assign(transactions=1).groupby(["store", "channel", "mode", "gateway"], as_index=False)
                                                             .agg(transactions=("transactions", "sum"), gross=("gross", "sum"), mdr=("mdr", "sum"), gst=("gst", "sum"), net=("net", "sum")), mode))
                      if total else summary_of(table_from_small(pd.DataFrame(columns=["store", "channel", "mode", "gateway", "transactions", "gross", "mdr", "gst", "net"]), mode)),
                      "rows": shown[["business_date", "gateway", "channel", "txn_id", "gross", "mdr", "gst", "net"]].to_dict("records")})
