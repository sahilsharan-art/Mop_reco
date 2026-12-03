"""The rest of the click-through (2026-12-02): every Summary / Cash / Float / CMS / Task / Exception figure down to its last leg - the bill number,
the gateway transaction id, the PTC voucher number, the CMS slip number.

ONE endpoint, `GET /drill/p/{panel}`, returns a uniform payload that the V2 panel draws:

    title, crumb, exact{label, value}, formula, note, strip[], breakdown{title, rows[]}, table{title, columns[], rows[], total, truncated}
    column.link / breakdown.row.link  =  {"panel": name, "query": {k: "$rowfield" | "literal"}}   or   {"level": {...}} (an older panel level)

so the NEXT level is named by the server and a new click-through needs no new screen code. Every number is read from tables and files the engine
already wrote; nothing is split by a made-up ratio (CLAUDE.md rule 5): if a split cannot be computed from data it is not shown. Read-only.

Panels: bill, txn, collected, open-bills, manual, refunds, unmapped-txns, cash, store-days, store-day, day-bills, vouchers, slips, tasks.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime

import pandas as pd
from fastapi import Depends, HTTPException, Request
from sqlalchemy import func

from mop_reco import exception_tables as et
from mop_reco import manual_match as mm
from mop_reco import mop_matrix
from mop_reco import queries as q
from mop_reco import refunds as rf
from mop_reco import store_scope
from mop_reco import store_sheet_source as source
from mop_reco import store_tasks as tasks
from api_v2_cache import cached_read
from api_v2_drill import _cache
from mop_reco.db import CmsSlip, Exception_, ManualMatch, R1BillLine, StoreDayAgg, TransactionRefund

LIMIT = 5000


# ---------------------------------------------------------------------------------------------------------------------- payload helpers
def link(panel: str, **query) -> dict:
    return {"panel": panel, "query": {k: str(v) for k, v in query.items()}}


def col(key: str, title: str = None, type: str = "text", to: dict = None) -> dict:
    return {"key": key, "title": title or key.replace("_", " ").capitalize(), "type": type, "link": to}


def panel(title, *, crumb=None, exact=None, formula=None, note=None, strip=None, breakdown=None, table=None, export=None) -> dict:
    return {"title": title, "crumb": crumb or title, "exact": exact, "formula": formula, "note": note, "strip": strip or [],
            "breakdown": breakdown, "table": table, "export": export or "detail"}


def table(title, columns, rows, total=None, truncated=False, count=None) -> dict:
    return {"title": title, "columns": columns, "rows": rows, "total": total, "truncated": truncated, "count": len(rows) if count is None else count}


def frame_rows(df: pd.DataFrame) -> list:
    return json.loads(df.to_json(orient="records", date_format="iso")) if len(df) else []


def _iso(d) -> str:
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def _sum(rows, key) -> float:
    return float(sum((r.get(key) or 0) for r in rows))


# ---------------------------------------------------------------------------------------------------------------------- the registry
def register(app, *, db, signed_in, cfg, clean, prefix, period, response_cache, data_version):
    registry = {}

    def reg(name):
        def deco(fn):
            registry[name] = fn
            return fn
        return deco

    @app.get(prefix + "/drill/p/{name}")
    def drill_panel(name: str, request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        if name not in registry:
            raise HTTPException(404, "That breakdown does not exist.")

        def compute():
            run, lo, hi, st = p
            query = dict(request.query_params)
            # a panel may name its own period (one store-day); the page's own store filter still bounds it
            if query.get("date_from") and query.get("date_to"):
                lo, hi = date.fromisoformat(query["date_from"]), date.fromisoformat(query["date_to"])
            return clean(registry[name](s, run, lo, hi, st, query, cfg()))
        return cached_read(response_cache, data_version, request, s, "drill/p/{name}", compute, name=name, run_id=p[0].id)

    def own_store(st, store):
        if store and not store_scope.contains(st, store):
            raise HTTPException(409, "That store is outside the store filter you have chosen.")
        return store

    # ------------------------------------------------------------------------------------------------------------------ bill  (a last leg)
    @reg("bill")
    def bill(s, run, lo, hi, st, qp, config):
        bill_no = (qp.get("bill_no") or "").strip()
        if not bill_no:
            raise HTTPException(422, "bill_no is required.")
        lines = (s.query(R1BillLine).filter(R1BillLine.run_id == run.id, R1BillLine.bill_no == bill_no).order_by(R1BillLine.line_seq).all())
        d = qp.get("business_date") or (lines[0].business_date if lines else None)
        store = qp.get("store") or (lines[0].store if lines else None)
        own_store(st, store)
        pos = pd.DataFrame()
        if d:
            f = source.WAREHOUSE / "pos_bill_wise" / f"{d}.parquet"
            if f.exists():
                cols = ["bill_no", "site_ref", "store", "mop", "mop_class", "amount", "created_by", "bill_time", "paytm_ref", "axis_ref", "bajaj_ref", "line_seq", "in_sale_universe"]
                pos = pd.read_parquet(f, columns=cols)
                pos = pos[pos["bill_no"].astype(str) == bill_no]
        if pos.empty and not lines:
            raise HTTPException(404, f"Bill {bill_no} is not in the loaded data.")
        by_line = {int(r.line_seq or 0): r for r in lines}
        rows = []
        for r in pos.itertuples(index=False) if len(pos) else []:
            hit = by_line.get(int(r.line_seq or 0))
            ref = next((x for x in (r.paytm_ref, r.axis_ref, r.bajaj_ref) if isinstance(x, str) and x.strip()), "")
            rows.append({"line": int(r.line_seq or 0), "mop": r.mop, "class": r.mop_class, "amount": float(r.amount or 0), "cashier": r.created_by,
                         "time": None if pd.isna(r.bill_time) else str(r.bill_time), "site_ref": r.site_ref, "reference": ref,
                         "status": ("Matched (" + (hit.match_tier or "reference") + ")") if hit is not None and hit.matched else ("Not matched" if hit is not None else "Not a gateway payment"),
                         "gateway": hit.matched_gateway if hit is not None and hit.matched else "", "txn_ref": hit.matched_txn_ref if hit is not None and hit.matched else "",
                         "payment_mode": hit.payment_mode if hit is not None and hit.matched else ""})
        manual = s.query(ManualMatch).filter(ManualMatch.bill_no == bill_no, ManualMatch.lifecycle == "active").all()
        mrows = [{"gateway": m.gateway, "txn_ref": m.transaction_ref, "amount": float(m.amount or 0), "operator": m.operator, "reason": m.reason_code,
                  "at": _iso(m.created_at)} for m in manual]
        excs = (s.query(Exception_).filter(Exception_.exception_key.like(f"%|{bill_no}|%")).all())
        erows = [{"type": e.type, "status": e.status, "amount": float(e.amount or 0), "key": e.exception_key} for e in excs]
        total = _sum(rows, "amount")
        sections = [table("Bill lines", [col("line", "Line", "int"), col("mop", "MOP"), col("amount", "Amount", "money"), col("cashier", "Cashier"), col("time", "Time"),
                                          col("site_ref", "Site reference"), col("reference", "Gateway reference"), col("status", "Status"), col("gateway", "Gateway"),
                                          col("txn_ref", "Matched transaction", to=link("txn", gateway="$gateway", ref="$txn_ref")), col("payment_mode", "Payment mode")], rows, total=total)]
        return panel(f"Bill {bill_no}", crumb=bill_no, exact={"label": f"{store} on {d}" if d else "Bill", "value": total},
                     note="The last leg: this bill's own lines as the POS recorded them, how each digital line was matched, and the gateway transaction behind it.",
                     strip=([{"label": "Manual match", "value": f"{m['gateway']} {m['txn_ref']}", "sub": f"by {m['operator']}"} for m in mrows]
                            + [{"label": "Exception", "value": e["status"], "sub": e["type"]} for e in erows]),
                     table=sections[0], export=f"bill-{bill_no}")

    # ------------------------------------------------------------------------------------------------------------------ txn  (a last leg)
    @reg("txn")
    def txn(s, run, lo, hi, st, qp, config):
        ref = (qp.get("ref") or "").strip()
        gateway = (qp.get("gateway") or "").strip().lower()
        if not ref:
            raise HTTPException(422, "ref is required.")
        pool = mm.targeted_pool(ref, warehouse=source.WAREHOUSE)
        if pool.empty:
            raise HTTPException(404, f"Transaction {ref} is not in the loaded gateway files.")
        row = pool[pool["txn_ref"].astype(str) == ref]
        if gateway and "gateway" in row:
            row = row[row["gateway"].astype(str).str.lower() == gateway] if len(row[row["gateway"].astype(str).str.lower() == gateway]) else row
        t = row.iloc[0]
        gw = str(t.get("gateway") or gateway)
        d = str(t.get("business_date") or "")
        extra = {}
        name = {"paytm": "paytm_settlement", "axis": "axis_edc", "bajaj": "bajaj"}.get(gw)
        idcol = {"paytm": "transaction_id", "axis": "RRN", "bajaj": "Transaction Id"}.get(gw)
        f = source.WAREHOUSE / name / f"{d}.parquet" if name else None
        if f is not None and f.exists():
            full = pd.read_parquet(f)
            full = full[full[idcol].astype(str) == ref]
            if len(full):
                extra = {k: (None if pd.isna(v) else v) for k, v in full.iloc[0].to_dict().items()}
        gross = float(t.get("amount") or 0)
        facts = [("Gateway", gw), ("Reference", ref), ("Business date", d), ("Store", t.get("store")), ("Status", t.get("status")), ("Type", t.get("txn_type")),
                 ("Payment mode", extra.get("payment_mode") or extra.get("CARD_TYPE") or extra.get("Card Scheme")), ("Time", extra.get("transaction_time")),
                 ("MDR", extra.get("commission") or extra.get("MDR") or extra.get("Total MDR")), ("GST", extra.get("gst") or extra.get("GST")),
                 ("Net settled", extra.get("settled_amount") or extra.get("NET_AMT") or extra.get("Net Amount")), ("Settlement reference", extra.get("utr_no") or extra.get("UTR") or extra.get("payout_id"))]
        rows = [{"field": k, "value": v} for k, v in facts if v not in (None, "", "nan")]
        owner = s.query(R1BillLine).filter(R1BillLine.run_id == run.id, R1BillLine.matched_txn_ref == ref).all()
        man = s.query(ManualMatch).filter(ManualMatch.transaction_ref == ref, ManualMatch.lifecycle == "active").all()
        refund = s.query(TransactionRefund).filter(TransactionRefund.transaction_ref == ref).all()
        bills = [{"bill_no": o.bill_no, "business_date": o.business_date, "store": o.store, "mop": o.mop, "amount": float(o.amount or 0), "how": f"System ({o.match_tier})"} for o in owner]
        bills += [{"bill_no": m.bill_no, "business_date": m.business_date, "store": m.store, "mop": m.mop, "amount": float(m.amount or 0), "how": f"Manual by {m.operator}"} for m in man]
        strip = [{"label": "Customer refund", "value": r.zoho_no, "sub": f"{r.customer_name} · {r.refund_status}"} for r in refund]
        return panel(f"Transaction {ref}", crumb=ref, exact={"label": f"{gw.title()} gross", "value": gross},
                     note=("This payment backs the bill(s) below." if bills else "No bill is matched to this transaction: it is an unmapped transaction unless a refund explains it."),
                     strip=strip, table=table("Bill(s) this transaction pays", [col("bill_no", "Bill no", to=link("bill", bill_no="$bill_no", business_date="$business_date", store="$store")),
                                                                                 col("business_date", "Date", "date"), col("store", "Store"), col("mop", "MOP"), col("amount", "Amount", "money"),
                                                                                 col("how", "Matched by")], bills, total=_sum(bills, "amount")),
                     breakdown={"title": "Transaction facts", "rows": [{"label": r["field"], "text": str(r["value"])} for r in rows]}, export=f"txn-{ref}")

    # ------------------------------------------------------------------------------------------------------------------ collected
    def collected_groups(s, run, lo, hi, st, store=None, d=None):
        """Matched digital bill lines grouped by (date, [store,] gateway, payment mode, mop): small, and the mode is decided per group.
        The store is part of the key only once a date or a store is chosen (the whole period by store would be hundreds of thousands of groups)."""
        with_store = bool(d or store)
        cols = [R1BillLine.business_date] + ([R1BillLine.store] if with_store else []) + [R1BillLine.matched_gateway, R1BillLine.payment_mode, R1BillLine.mop]
        qy = (s.query(*cols, func.count(R1BillLine.id), func.sum(R1BillLine.amount))
              .filter(R1BillLine.run_id == run.id, R1BillLine.matched.is_(True), R1BillLine.business_date >= lo.isoformat(), R1BillLine.business_date <= hi.isoformat()))
        if st:
            qy = qy.filter(store_scope.clause(R1BillLine.store, st))
        if store:
            qy = qy.filter(R1BillLine.store == store)
        if d:
            qy = qy.filter(R1BillLine.business_date == d)
        out = []
        for row in qy.group_by(*cols).all():
            if with_store:
                bd, store_, gw, pm, mop, n, amt = row
            else:
                (bd, gw, pm, mop, n, amt), store_ = row, None
            out.append({"business_date": bd, "store": store_, "gateway": gw or "", "mode": mop_matrix.classify_digital_mode(gw, pm, mop), "count": int(n or 0), "amount": float(amt or 0), "source": "system"})
        return out

    def manual_overlay(s, lo, hi, st, store=None, d=None):
        """Active manual matches whose bill the engine left unmatched: same shape as collected_groups (mode from the matched transaction's own mode)."""
        qy = s.query(ManualMatch).filter(ManualMatch.lifecycle == "active", ManualMatch.business_date >= lo.isoformat(), ManualMatch.business_date <= hi.isoformat())
        if st:
            qy = qy.filter(store_scope.clause(ManualMatch.store, st))
        if store:
            qy = qy.filter(ManualMatch.store == store)
        if d:
            qy = qy.filter(ManualMatch.business_date == d)
        out = []
        for m in qy.all():
            pm = None
            try:
                pm = ((json.loads(m.validation_detail or "{}").get("txn") or {}).get("payment_mode"))
            except (ValueError, TypeError):
                pm = None
            out.append({"business_date": m.business_date, "store": m.store, "gateway": m.gateway, "mode": mop_matrix.classify_digital_mode(m.gateway, pm, m.mop),
                        "count": 1, "amount": float(m.amount or 0), "source": "manual", "bill_no": m.bill_no, "mop": m.mop, "txn_ref": m.transaction_ref})
        return out

    @reg("collected")
    def collected(s, run, lo, hi, st, qp, config):
        mode = qp.get("mode", "digital")
        if mode not in ("digital", "upi", "card", "total"):
            raise HTTPException(422, "mode must be total, digital, upi or card.")
        d, store = qp.get("business_date"), own_store(st, qp.get("store"))
        want = (lambda r: True) if mode in ("digital", "total") else (lambda r: r["mode"] == mode)
        src = qp.get("source", "all")
        if mode == "total" and not d and not store:
            # Total collected = digital matched + cash (banked or held) + self-collected gift vouchers: the matrix's own three figures, each opening its own breakdown
            m = source.mop_particulars_matrix(s, run.id, lo, hi, st)
            parts = [("Digital — matched to a gateway transaction", m.total_digital.collected, link("collected", mode="digital")),
                     ("Cash — banked via CMS or held at store", m.total_cash.collected, {"level": {"kind": "sale-dates", "focus": "cash"}}),
                     ("Gift vouchers redeemed — self-collected", m.gift_voucher_redeemed, {"level": {"kind": "sale-dates", "focus": "gift_voucher"}})]
            tot = m.total_sale.collected
            return panel("Total collected", crumb="Total collected", exact={"label": "Collected — whole period", "value": tot},
                         formula="Collected = digital matched to a gateway transaction + cash sale + gift vouchers (self-collected). Credit notes are not collections.",
                         note="Click an amount to see what it is made of.",
                         breakdown={"title": "What was collected", "rows": [{"label": lab, "amount": float(v), "share_pct": (float(v) / tot * 100) if tot else 0.0, "link": lk} for lab, v, lk in parts if v]},
                         export="collected-total")
        groups = [r for r in collected_groups(s, run, lo, hi, st, store, d) if want(r)] if src != "manual" else []
        # the engine's own unmatched-then-manual bills are NOT in r1 matched, so they are added from the manual register
        groups += [r for r in manual_overlay(s, lo, hi, st, store, d) if want(r)] if src != "system" else []
        label = {"digital": "Digital", "total": "Digital", "upi": "UPI", "card": "Card"}[mode]
        total = _sum(groups, "amount")
        by = {}
        for r in groups:
            k = (r["gateway"], r["mode"], r["source"])
            by.setdefault(k, {"label": f"{r['gateway'].title() or 'Manual'} {r['mode'].upper() if r['mode'] in ('upi',) else r['mode']}" + (" — matched by a person" if r["source"] == "manual" else ""), "amount": 0.0, "count": 0})
            by[k]["amount"] += r["amount"]
            by[k]["count"] += r["count"]
        breakdown = {"title": "Collected by gateway and mode", "rows": [{**v, "share_pct": (v["amount"] / total * 100) if total else 0.0} for v in sorted(by.values(), key=lambda x: -x["amount"])]}
        formula = ("Collected = bill lines matched to a successful gateway transaction (by the engine) + bills matched by a person. Mode comes from the matched transaction, never from the MOP name.")
        if store and d:      # last leg: the bills
            lines = (s.query(R1BillLine).filter(R1BillLine.run_id == run.id, R1BillLine.matched.is_(True), R1BillLine.business_date == d, R1BillLine.store == store).limit(LIMIT + 1).all())
            rows = [{"bill_no": r.bill_no, "mop": r.mop, "amount": float(r.amount or 0), "gateway": r.matched_gateway, "txn_ref": r.matched_txn_ref,
                     "mode": mop_matrix.classify_digital_mode(r.matched_gateway, r.payment_mode, r.mop), "tier": r.match_tier, "days_apart": r.date_diff_days or 0, "source": "System"} for r in lines]
            rows = [r for r in rows if want(r)] if src != "manual" else []
            rows += [{"bill_no": r["bill_no"], "mop": r["mop"], "amount": r["amount"], "gateway": r["gateway"], "txn_ref": r["txn_ref"], "mode": r["mode"], "tier": "Manual",
                      "days_apart": 0, "source": "Manual"} for r in manual_overlay(s, lo, hi, st, store, d) if want(r)] if src != "system" else []
            cols = [col("bill_no", "Bill no", to=link("bill", bill_no="$bill_no", business_date=d, store=store)), col("mop", "MOP"), col("amount", "Amount", "money"), col("mode", "Mode"),
                    col("gateway", "Gateway"), col("txn_ref", "Gateway transaction", to=link("txn", gateway="$gateway", ref="$txn_ref")), col("tier", "Matched by"), col("days_apart", "Days apart", "int")]
            return panel(f"{label} collected — {store} · {d}", crumb=f"{store}", exact={"label": f"{label} collected", "value": _sum(rows, "amount")}, formula=formula,
                         breakdown=breakdown, table=table("Matched bills and their transactions", cols, rows[:LIMIT], total=_sum(rows, "amount"), truncated=len(rows) > LIMIT), export=f"collected-{store}-{d}")
        if d:                # stores of one date
            per = {}
            for r in groups:
                x = per.setdefault(r["store"], {"store": r["store"], "bills": 0, "amount": 0.0})
                x["bills"] += r["count"]
                x["amount"] += r["amount"]
            rows = sorted(per.values(), key=lambda x: -x["amount"])
            return panel(f"{label} collected — {d}", crumb=d, exact={"label": f"{label} collected on {d}", "value": total}, formula=formula, breakdown=breakdown,
                         table=table("Store-wise collected", [col("store", "Store"), col("bills", "Matched lines", "int"),
                                                              col("amount", "Collected", "money", to=link("collected", mode=mode, source=src, business_date=d, store="$store"))], rows, total=total), export=f"collected-{d}")
        per = {}
        for r in groups:
            x = per.setdefault(r["business_date"], {"business_date": r["business_date"], "bills": 0, "amount": 0.0})
            x["bills"] += r["count"]
            x["amount"] += r["amount"]
        rows = sorted(per.values(), key=lambda x: x["business_date"], reverse=True)
        return panel(f"{label} collected — date-wise", crumb=f"{label} collected", exact={"label": f"{label} collected — whole period", "value": total}, formula=formula, breakdown=breakdown,
                     note="Click a date's amount for its stores, then a store's amount for its bills and the gateway transaction behind each.",
                     table=table("Date-wise collected", [col("business_date", "Business date", "date"), col("bills", "Matched lines", "int"),
                                                         col("amount", "Collected", "money", to=link("collected", mode=mode, source=src, business_date="$business_date"))], rows, total=total), export="collected-by-date")

    # ------------------------------------------------------------------------------------------------------------------ open bills (receivable)
    def open_reasons(s, run, lo, hi, st) -> pd.DataFrame:
        """Why each OPEN bill line is open, one reason per line, over exactly the lines the Not-received figure counts (a bill a person has since matched is
        excluded, so the reasons add up to that figure). Same precedence as queries.unmatched_by_reason (CLAUDE.md 6.9a); the 'matched twin' test asks the database
        one date at a time, which is 10x faster on PostgreSQL than three large IN lists."""
        manual_nos = q._active_manual_bill_nos(s, lo, hi, st)
        qy = q._apply_bill_filters(s.query(R1BillLine.bill_no, R1BillLine.business_date, R1BillLine.store, R1BillLine.amount, R1BillLine.match_tier,
                                           R1BillLine.paytm_ref, R1BillLine.axis_ref, R1BillLine.bajaj_ref), run.id, lo, hi, st).filter(R1BillLine.matched.is_(False))
        lines = [r for r in qy.all() if r.bill_no not in manual_nos]
        by_date = {}
        for r in lines:
            by_date.setdefault(r.business_date, set()).add((r.store, r.amount))
        twins = set()
        for d, pairs in by_date.items():
            rows = (s.query(R1BillLine.store, R1BillLine.amount).filter(R1BillLine.run_id == run.id, R1BillLine.business_date == d, R1BillLine.matched.is_(True),
                                                                      R1BillLine.store.in_({p[0] for p in pairs})).distinct().all())
            twins |= {(d, r.store, r.amount) for r in rows if (r.store, r.amount) in pairs}
        blank = lambda v: v is None or str(v).strip() in ("", "nan", "None")  # noqa: E731
        counts = {}
        for r in lines:
            if not (blank(r.paytm_ref) and blank(r.axis_ref) and blank(r.bajaj_ref)):
                reason = "reference_present_txn_not_found"
            elif r.match_tier == "Ambiguous":
                reason = "ambiguous_multiple_candidates"
            elif (r.business_date, r.store, r.amount) in twins:
                reason = "suspected_duplicate_bill"
            else:
                reason = "no_reference_at_pos"
            n, v = counts.get(reason, (0, 0.0))
            counts[reason] = (n + 1, v + float(r.amount or 0))
        return pd.DataFrame([{"reason": k, "label": q.REASON_LABEL[k], "bills": counts[k][0], "value": counts[k][1]} for k in q.REASON_ORDER if k in counts],
                            columns=["reason", "label", "bills", "value"])

    @reg("open-bills")
    def open_bills(s, run, lo, hi, st, qp, config):
        store, d = own_store(st, qp.get("store")), qp.get("business_date")
        formula = "Digital receivable = digital bill lines with no matched gateway transaction (the engine's result, less bills a person matched since)."
        if store:
            frame = q.not_received_bills(s, run.id, store, d or lo, d or hi)
            rows = frame_rows(frame)
            return panel(f"Open bills — {store}" + (f" · {d}" if d else ""), crumb=store, exact={"label": "Not received", "value": _sum(rows, "amount")}, formula=formula,
                         table=table("Open bills", [col("business_date", "Date", "date"), col("bill_no", "Bill no", to=link("bill", bill_no="$bill_no", business_date="$business_date", store=store)),
                                                    col("mop", "MOP"), col("amount", "Amount", "money"), col("reason", "Why it is open"), col("paytm_ref", "Paytm ref"), col("axis_ref", "Axis ref"),
                                                    col("bajaj_ref", "Bajaj ref")], rows[:LIMIT], total=_sum(rows, "amount"), truncated=len(rows) > LIMIT), export=f"open-bills-{store}")
        reasons, stores = _cache.get(("open", run.id, lo, hi, st, s.query(func.count(ManualMatch.id), func.max(ManualMatch.id)).filter(ManualMatch.lifecycle == "active").one()),
                                     lambda: (open_reasons(s, run, lo, hi, st), q.not_received_by_store(s, run.id, lo, hi, st)))
        srows = frame_rows(stores)
        total = _sum(srows, "not_received")
        brows = [{"label": r["label"], "count": int(r["bills"]), "amount": float(r["value"]), "share_pct": (float(r["value"]) / total * 100) if total else 0.0} for r in frame_rows(reasons)]
        return panel("Open bills — not received", crumb="Open bills", exact={"label": "Amount not received", "value": total}, formula=formula,
                     note="Open digital bills stay in UPI receivable until matched (the provisional rule). Credit notes net into the Total receivable column separately.",
                     breakdown={"title": "Why these bills are open (one reason per bill)", "rows": brows},
                     table=table("Stores to ring, biggest first", [col("store", "Store"), col("bills", "Bills", "int"), col("oldest_bill_date", "Oldest", "date"),
                                                                   col("not_received", "Not received", "money", to=link("open-bills", store="$store"))], srows, total=total), export="open-bills")

    # ------------------------------------------------------------------------------------------------------------------ manual matches / refunds / unmapped
    @reg("manual")
    def manual(s, run, lo, hi, st, qp, config):
        frame = q.manual_match_bill_report(s, lo, hi, st)
        rows = frame_rows(frame)
        live = [r for r in rows if r.get("status") == "active"]
        return panel("Bills matched by a person", crumb="Manual matches", exact={"label": "Active manual matches", "value": _sum(live, "amount")},
                     note="Every match carries who recorded it and the reason; reversed or superseded ones stay in the list (the audit trail).",
                     table=table("Manual matches", [col("date", "Date", "date"), col("store", "Store"), col("bill_no", "Bill no", to=link("bill", bill_no="$bill_no", business_date="$date", store="$store")),
                                                    col("mop", "MOP"), col("amount", "Amount", "money"), col("gateway", "Gateway"),
                                                    col("transaction_id", "Transaction", to=link("txn", gateway="$gateway", ref="$transaction_id")), col("matched_by", "By"), col("reason", "Reason"),
                                                    col("status", "Status")], rows[:LIMIT], total=_sum(live, "amount"), truncated=len(rows) > LIMIT), export="manual-matches")

    @reg("refunds")
    def refunds_panel(s, run, lo, hi, st, qp, config):
        rows = frame_rows(rf.refund_table(s, lo, hi, st))
        return panel("Customer refunds", crumb="Refunds", exact={"label": "Refunded to customers", "value": _sum(rows, "amount")},
                     note="A refund closes the unmapped transaction; it is never revenue and never a bill match.",
                     table=table("Refunds", [col("business_date", "Date", "date"), col("store", "Store"), col("gateway", "Gateway"),
                                             col("transaction_id", "Transaction", to=link("txn", gateway="$gateway", ref="$transaction_id")), col("amount", "Amount", "money"),
                                             col("zoho_no", "Zoho no"), col("customer_name", "Customer"), col("refund_date", "Refund date", "date"), col("status", "Status")], rows[:LIMIT],
                                 total=_sum(rows, "amount"), truncated=len(rows) > LIMIT), export="refunds")

    @reg("unmapped-txns")
    def unmapped(s, run, lo, hi, st, qp, config):
        store = own_store(st, qp.get("store"))
        frame, total, value = q.exception_page(s, lo, hi, store or st, q.RECEIVED_NOT_BILLED_TYPES, ("open", "under_investigation"), limit=LIMIT, offset=0, sort=q.DEFAULT_EXCEPTION_SORT)
        rows = frame_rows(et.txn_frame(s, frame))
        return panel("Unmapped transactions", crumb="Unmapped transactions", exact={"label": "Received, not billed", "value": float(value)},
                     note="A successful gateway payment with no bill behind it: money we received but never recorded.",
                     table=table("Open unmapped transactions", [col("date", "Date", "date"), col("gateway", "Gateway"), col("transaction_id", "Transaction", to=link("txn", gateway="$gateway", ref="$transaction_id")),
                                                                col("store", "Store"), col("amount", "Amount", "money"), col("payment_mode", "Mode"), col("status", "Status")],
                                 [{**r, "date": r.get("date") or r.get("business_date")} for r in rows], total=float(value), truncated=int(total) > LIMIT, count=int(total)), export="unmapped-transactions")

    # ------------------------------------------------------------------------------------------------------------------ cash
    def agg_rows(s, run, lo, hi, st, store=None):
        qy = s.query(StoreDayAgg).filter(StoreDayAgg.run_id == run.id, StoreDayAgg.business_date >= lo.isoformat(), StoreDayAgg.business_date <= hi.isoformat())
        if st:
            qy = qy.filter(store_scope.clause(StoreDayAgg.store, st))
        if store:
            qy = qy.filter(StoreDayAgg.store == store)
        return qy.order_by(StoreDayAgg.store, StoreDayAgg.business_date).all()

    CASH_FORMULA = "Closing at store = Opening + Cash sale − Cash deposit + Expense / income. Deposit − Cash received = what the agency still owes the bank credit for."

    @reg("cash")
    def cash(s, run, lo, hi, st, qp, config):
        metric = qp.get("metric", "closing")
        rows = agg_rows(s, run, lo, hi, st)
        per = {}
        for r in rows:
            x = per.setdefault(r.store, {"store": r.store, "opening": float(r.opening_balance), "sale": 0.0, "deposit": 0.0, "expense": 0.0, "received": 0.0, "closing": 0.0, "first": r.business_date})
            x["sale"] += float(r.cash_sale)
            x["deposit"] += float(r.cash_deposit)
            x["expense"] += float(r.cash_expense_income)
            x["received"] += float(r.cash_received)
            x["closing"] = float(r.closing_balance)
        out = sorted(per.values(), key=lambda x: -abs(x.get({"opening": "opening", "cash_sale": "sale", "deposit": "deposit", "expense": "expense", "received": "received", "receivable": "deposit"}.get(metric, "closing"), 0)))
        for x in out:
            x["gap"] = x["deposit"] - x["received"]
        sums = {"opening": _sum(out, "opening"), "cash_sale": _sum(out, "sale"), "deposit": _sum(out, "deposit"), "expense": _sum(out, "expense"), "closing": _sum(out, "closing"),
                "received": _sum(out, "received"), "receivable": max(0.0, _sum(out, "deposit") - _sum(out, "received"))}
        names = {"opening": "Opening balance", "cash_sale": "Cash sale", "deposit": "Cash deposit", "expense": "Expense / income", "closing": "Closing at store", "received": "Cash received (bank credited)",
                 "receivable": "Cash receivable (deposited, not yet credited)"}
        if metric not in names:
            raise HTTPException(422, "Unknown cash metric.")
        days = lambda **extra: link("store-days", store="$store", **extra)  # noqa: E731
        cols = [col("store", "Store", to=days()), col("opening", "Opening (first day)", "money", to=days()), col("sale", "Cash sale", "money", to=days()),
                col("deposit", "Cash deposit", "money", to=link("vouchers", store="$store", kind="deposit")), col("expense", "Expense / income", "money", to=link("vouchers", store="$store", kind="expense")),
                col("closing", "Closing (last day)", "money", to=days()), col("received", "Cash received", "money", to=link("slips", store="$store")), col("gap", "Deposit − received", "money")]
        note = ("Opening is the first day's opening balance and closing the last day's, summed over stores (a balance, not a flow). Receivable is floored at nil once, over the whole selection, "
                "never per store-day (a credit posted against another date can make a single day negative).")
        return panel(names[metric], crumb=names[metric], exact={"label": names[metric], "value": sums[metric]}, formula=CASH_FORMULA, note=note,
                     table=table("Store-wise cash book", cols, out[:LIMIT], total=None, truncated=len(out) > LIMIT), export=f"cash-{metric}")

    @reg("store-days")
    def store_days(s, run, lo, hi, st, qp, config):
        store = own_store(st, qp.get("store"))
        rows = agg_rows(s, run, lo, hi, st, store)
        out = [{"business_date": r.business_date, "opening": float(r.opening_balance), "digital": float(r.digital_sale), "cash_sale": float(r.cash_sale), "deposit": float(r.cash_deposit),
                "expense": float(r.cash_expense_income), "received": float(r.cash_received), "closing": float(r.closing_balance), "float": float(r.float_amount)} for r in rows]
        out.sort(key=lambda x: x["business_date"], reverse=True)
        day = lambda c: col(c[0], c[1], "money", to=link("store-day", store=store, business_date="$business_date"))  # noqa: E731
        return panel(f"{store} — day by day", crumb=store, exact={"label": f"{store} closing on the last day", "value": out[0]["closing"] if out else 0.0}, formula=CASH_FORMULA,
                     note="Click a date to open that store-day's ledger.",
                     table=table("Store-days", [col("business_date", "Date", "date", to=link("store-day", store=store, business_date="$business_date"))] + [day(c) for c in
                                [("opening", "Opening"), ("digital", "Digital sale"), ("cash_sale", "Cash sale"), ("deposit", "Cash deposit"), ("expense", "Expense / income"),
                                 ("received", "Cash received"), ("closing", "Closing"), ("float", "Float")]], out[:LIMIT], truncated=len(out) > LIMIT), export=f"store-days-{store}")

    @reg("store-day")
    def store_day(s, run, lo, hi, st, qp, config):
        store, d = own_store(st, qp.get("store")), qp.get("business_date")
        if not store or not d:
            raise HTTPException(422, "store and business_date are required.")
        r = s.query(StoreDayAgg).filter_by(run_id=run.id, store=store, business_date=d).first()
        if r is None:
            raise HTTPException(404, f"No store-day record for {store} on {d}.")
        dd = {"date_from": d, "date_to": d}
        opens = frame_rows(q.not_received_bills(s, run.id, store, d, d))
        comp = [
            {"component": "Digital sale (POS bills)", "amount": float(r.digital_sale), "to": link("day-bills", store=store, business_date=d, channel="digital")},
            {"component": "Cash sale (POS bills)", "amount": float(r.cash_sale), "to": link("day-bills", store=store, business_date=d, channel="cash")},
            {"component": f"Digital not received ({len(opens)} open bill(s))", "amount": _sum(opens, "amount"), "to": link("open-bills", store=store, business_date=d) if opens else None},
            {"component": "Opening balance", "amount": float(r.opening_balance), "to": None},
            {"component": "Cash deposit to CMS", "amount": float(r.cash_deposit), "to": link("vouchers", store=store, kind="deposit", **dd)},
            {"component": "Expense / income (petty cash)", "amount": float(r.cash_expense_income), "to": link("vouchers", store=store, kind="expense", **dd)},
            {"component": "Cash received (bank credited, by deposit date)", "amount": float(r.cash_received), "to": link("slips", store=store, **dd)},
            {"component": "Closing balance", "amount": float(r.closing_balance), "to": None},
            {"component": "Float (opening − deposit)", "amount": float(r.float_amount), "to": None},
        ]
        excs = (s.query(Exception_).filter(Exception_.store == store, Exception_.business_date == d).all())
        erows = [{"type": e.type, "key": e.exception_key, "amount": float(e.amount or 0), "status": e.status} for e in excs]
        tbl = table("Components — click an amount to open what it is made of",
                    [col("component", "Component"), {**col("amount", "Amount", "money"), "link_field": "to"}], comp)
        return panel(f"{store} · {d}", crumb=d, exact={"label": "Closing balance", "value": float(r.closing_balance)}, formula=CASH_FORMULA,
                     note=("No exceptions are recorded on this store-day." if not erows else f"{len(erows)} exception(s) are recorded on this store-day: " + ", ".join(sorted({e['type'] for e in erows})) + "."),
                     table=tbl, export=f"store-day-{store}-{d}")

    # ------------------------------------------------------------------------------------------------------------------ bills of a store-day
    @reg("day-bills")
    def day_bills(s, run, lo, hi, st, qp, config):
        store, d, channel = own_store(st, qp.get("store")), qp.get("business_date"), qp.get("channel", "all")
        f = source.WAREHOUSE / "pos_bill_wise" / f"{d}.parquet"
        if not f.exists():
            raise HTTPException(409, f"No POS bill data is stored for {d}.")
        pos = pd.read_parquet(f, columns=["bill_no", "site_ref", "store", "mop", "mop_class", "amount", "created_by", "bill_time", "in_sale_universe", "line_seq"])
        pos = pos[(pos["store"] == store) & pos["in_sale_universe"].fillna(False).astype(bool) & pos["bill_no"].notna()]
        if channel == "cash":
            pos = pos[pos["mop_class"] == "cash"]
        elif channel == "digital":
            pos = pos[pos["mop_class"].isin(["digital", "digital_noref"])]
        rows = [{"bill_no": str(r.bill_no), "mop": r.mop, "amount": float(r.amount or 0), "cashier": r.created_by, "time": None if pd.isna(r.bill_time) else str(r.bill_time), "site_ref": r.site_ref}
                for r in pos.itertuples(index=False)]
        rows.sort(key=lambda r: (r["time"] or "", r["bill_no"]))
        return panel(f"{store} · {d} — {channel} bills", crumb=f"{channel} bills", exact={"label": f"{channel.title()} sale", "value": _sum(rows, "amount")},
                     table=table("Bills", [col("bill_no", "Bill no", to=link("bill", bill_no="$bill_no", business_date=d, store=store)), col("mop", "MOP"), col("amount", "Amount", "money"),
                                           col("cashier", "Cashier"), col("time", "Time"), col("site_ref", "Site reference")], rows[:LIMIT], total=_sum(rows, "amount"), truncated=len(rows) > LIMIT),
                     export=f"bills-{store}-{d}")

    # ------------------------------------------------------------------------------------------------------------------ vouchers and slips (last legs)
    @reg("vouchers")
    def vouchers(s, run, lo, hi, st, qp, config):
        store, kind = own_store(st, qp.get("store")), qp.get("kind", "all")
        dates = {x.isoformat() for x in pd.date_range(lo, hi).date}
        folder = source.WAREHOUSE / "ptc"
        frames = []
        for f in sorted(folder.glob("*.parquet")) if folder.exists() else []:
            if f.stem in dates:
                frames.append(pd.read_parquet(f, columns=["store", "business_date", "voucher_no", "mode", "head", "ledger", "amount", "remarks", "is_deposit"]))
        frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["store", "business_date", "voucher_no", "mode", "head", "ledger", "amount", "remarks", "is_deposit"])
        if store:
            frame = frame[frame["store"] == store]
        elif st:
            frame = frame[store_scope.mask(frame["store"], st)]
        if kind == "deposit":
            frame = frame[frame["is_deposit"].fillna(False).astype(bool)]
        elif kind == "expense":
            frame = frame[~frame["is_deposit"].fillna(False).astype(bool)]
        rows = frame_rows(frame.drop(columns=["is_deposit"]).sort_values(["business_date", "voucher_no"], ascending=[False, True]).head(LIMIT + 1))
        total = float(frame["amount"].sum()) if len(frame) else 0.0
        what = {"deposit": "Cash / CMS deposit vouchers", "expense": "Petty cash vouchers (expense / income)", "all": "Petty cash vouchers"}.get(kind, "Vouchers")
        return panel(f"{what}" + (f" — {store}" if store else ""), crumb=what, exact={"label": what, "value": total},
                     note="PTC vouchers as booked: payments are negative, receipts positive. Deposits are the PTC head 'Cash/CMS Deposit' (ledger CMS-RECD.).",
                     table=table("Vouchers", [col("business_date", "Date", "date"), col("voucher_no", "Voucher no"), col("mode", "Mode"), col("head", "Head"), col("ledger", "Ledger"),
                                              col("amount", "Amount", "money"), col("remarks", "Remarks")], rows[:LIMIT], total=total, truncated=len(rows) > LIMIT, count=len(frame)),
                     export=f"vouchers-{store or 'all'}")

    @reg("slips")
    def slips(s, run, lo, hi, st, qp, config):
        store = own_store(st, qp.get("store"))
        qy = s.query(CmsSlip).filter(CmsSlip.run_id == run.id, CmsSlip.dep_date >= lo.isoformat(), CmsSlip.dep_date <= hi.isoformat())
        if store:
            qy = qy.filter(CmsSlip.store == store)
        elif st:
            qy = qy.filter(store_scope.clause(CmsSlip.store, st))
        if qp.get("row_type"):
            qy = qy.filter(CmsSlip.row_type == qp["row_type"])
        got = qy.order_by(CmsSlip.dep_date.desc(), CmsSlip.slip_no).limit(LIMIT * 4 + 1).all()
        if qp.get("lag") in ("0", "1"):      # CMS Reco: credited on the deposit day (0) or the next day (1)
            want_lag = int(qp["lag"])
            got = [r for r in got if r.dep_date and r.cr_date and (date.fromisoformat(r.cr_date) - date.fromisoformat(r.dep_date)).days == want_lag and r.row_type == "COL"]
        rows = []
        for r in got:
            lag = None
            if r.dep_date and r.cr_date:
                lag = (date.fromisoformat(r.cr_date) - date.fromisoformat(r.dep_date)).days
            # the credit counted for the store is SLIPAMOUNT for COL, ADJ for ADJ.CR., minus RECOVEREDAMOUNT for ADJ.DB. (CLAUDE.md 6.9d)
            amt = float(r.amount or 0) if r.row_type == "COL" else float(r.adj or 0) if r.row_type == "ADJ.CR." else -float(r.recovered or 0) if r.row_type == "ADJ.DB." else 0.0
            rows.append({"dep_date": r.dep_date, "cr_date": r.cr_date, "slip_no": r.slip_no, "pickup_code": r.pickup_code, "location": r.location, "type": r.row_type, "amount": amt, "lag_days": lag, "store": r.store})
        total = _sum(rows, "amount")
        return panel("CMS credit slips" + (f" — {store}" if store else ""), crumb="CMS slips", exact={"label": "Credited by the agency (by deposit date)", "value": total},
                     note="Each slip is one pickup the agency credited. Credit date − deposit date is the lag; ZPO rows carry no date and are not listed.",
                     table=table("Slips", [col("dep_date", "Deposit date", "date"), col("cr_date", "Credit date", "date"), col("slip_no", "Slip no"), col("pickup_code", "Pickup code"), col("location", "Location"),
                                           col("type", "Type"), col("amount", "Amount", "money"), col("lag_days", "Lag (days)", "int"), col("store", "Store")], rows[:LIMIT], total=total, truncated=len(rows) > LIMIT),
                     export=f"cms-slips-{store or 'all'}")

    # ------------------------------------------------------------------------------------------------------------------ store tasks
    @reg("tasks")
    def task_panel(s, run, lo, hi, st, qp, config):
        store, ttype = own_store(st, qp.get("store")), qp.get("type")
        types = [ttype] if ttype else None
        statuses = [tasks.OPEN, tasks.REPLIED, tasks.UNDER_REVIEW]
        frame = tasks.tasks_page(s, date.today(), "Overdue first, oldest due", LIMIT, 0, date_from=lo, date_to=hi, store=store or st, types=types, statuses=statuses)
        rows = frame_rows(frame)
        for r in rows:
            m = re.match(r"Bill (.+?)(?:,|$)", str(r.get("Detail") or "")) if r.get("Type") == "Open bill" else None
            r["bill_no"] = m.group(1) if m else ""
        total = _sum(rows, "Amount")
        by_type = {}
        for r in rows:
            x = by_type.setdefault(r.get("Type"), {"label": r.get("Type"), "count": 0, "amount": 0.0})
            x["count"] += 1
            x["amount"] += float(r.get("Amount") or 0)
        # one type = one meaning of "amount"; across types (bill value, float, deposit) a single sum would mean nothing, so only the split is shown
        exact = {"label": f"{ttype or 'Live'} tasks", "value": total} if ttype else None
        return panel("Store tasks" + (f" — {ttype}" if ttype else ""), crumb="Store tasks", exact=exact,
                     breakdown=None if ttype else {"title": "Live tasks by type (an amount is that type's own: bill value, float, or deposit)", "rows": list(by_type.values())},
                     note="Live = open, replied or under review. A task closes itself when the data clears it.",
                     table=table("Tasks", [col("Task id", "Task"), col("Type", "Type"), col("Store", "Store"), col("Business date", "Date", "date"), col("Detail", "Detail"), col("Amount", "Amount", "money"),
                                           col("Status", "Status"), col("Due by", "Due by", "date"), col("bill_no", "Bill no", to=link("bill", bill_no="$bill_no", business_date="$Business date", store="$Store"))],
                                 rows, total=total, count=len(rows)), export="store-tasks")
