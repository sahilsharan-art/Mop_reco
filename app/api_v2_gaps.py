"""V2 parity gaps closed on 25 Nov 2026 (docs/V2_AUDIT_2026-11-25.md, section 3): the Float screen, the Summary tables, and the
Exceptions pairing (Txn 1 / Txn 2 against every open bill). Every figure and every rule comes from the engines the Streamlit pages use
(`float_tracker`, `store_sheet`, `store_sheet_source`, `queries.match_overview`, `exception_pairing`, `exception_tables`, `manual_match`);
this module only shapes them for the React screens. Nothing here reads a raw source file.
"""
from __future__ import annotations

import dataclasses
import json
import threading
import time
from datetime import date
from io import BytesIO
from typing import Literal

import pandas as pd
from fastapi import Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from api_v2_cache import cached_read
from mop_reco import exception_pairing as ep
from mop_reco import exception_tables as et
from mop_reco import float_tracker as floats
from mop_reco import manual_match as mm
from mop_reco import queries as q
from mop_reco import store_scope
from mop_reco import store_sheet as ss
from mop_reco import store_sheet_source as source
from mop_reco import store_task_aging as task_aging
from mop_reco import store_task_summary as task_summary
from mop_reco import store_tasks as tasks
from mop_reco import table_upload as tu
from mop_reco.gateway_frame import _dates as _day_set, _files as _warehouse_files
from mop_reco.db import CmsSlip, Exception_, ManualMatch, Run, StoreTask, TransactionRefund
from mop_reco.export import ExportMeta, build_export
from sqlalchemy import func

LIVE = ("open", "under_investigation")
BILL_TYPES = q.NOT_RECEIVED_TYPES
TXN_TYPES = q.RECEIVED_NOT_BILLED_TYPES + ("original_txn_not_found", "store_ambiguous")
FLOAT_VIEWS = ("unremarked", "high", "weekend", "all")
MATCH_REASON = "manual_match_by_bill"
TXN_MATCH_REASON = "manual_match_by_transaction"


CASH_SHORT_HEAD = "Cashier Short/Excess"        # the PTC head, matched exactly (case-sensitive, no stripping)
DEFAULT_CASH_SHORT_THRESHOLD = 5000.0


def cash_short_net_by_store(lo: date, hi: date, store=None) -> dict:
    """{store: net PTC amount} of the `Cashier Short/Excess` vouchers in the warehouse partitions of lo..hi (a PAYMENT is negative, so a net
    negative sum is a shortage). Reads only the three columns it needs; a missing folder or partition simply gives nothing."""
    frames = []
    for path in _warehouse_files("ptc", _day_set(lo, hi)):
        part = pd.read_parquet(path, columns=["store", "head", "amount"])
        frames.append(part[part["head"] == CASH_SHORT_HEAD])
    if not frames:
        return {}
    frame = pd.concat(frames, ignore_index=True)
    frame["amount"] = pd.to_numeric(frame["amount"], errors="coerce").fillna(0.0)
    frame = frame[store_scope.mask(frame["store"], store)]
    return {str(k): float(v) for k, v in frame.groupby("store")["amount"].sum().items()}


class PairMatch(BaseModel):
    run_id: int
    bill_no: str = Field(min_length=1, max_length=200)
    txn1: str = Field(default="", max_length=200)
    txn2: str = Field(default="", max_length=200)
    shared_bill_nos: list[str] = Field(default_factory=list, max_length=20)


class TxnMatch(BaseModel):
    run_id: int
    gateway: str = Field(min_length=1, max_length=50)
    transaction_id: str = Field(min_length=1, max_length=200)
    bill_no: str = Field(min_length=1, max_length=200)


class ClusterPair(BaseModel):
    run_id: int


def _xlsx(frame: pd.DataFrame) -> bytes:
    out = BytesIO()
    with pd.ExcelWriter(out, engine="xlsxwriter", engine_kwargs={"options": {"strings_to_formulas": False, "strings_to_urls": False}}) as w:
        frame.to_excel(w, index=False, sheet_name="float_remarks")
    return out.getvalue()


def register(app, *, db, signed_in, cfg, factory, clean, prefix, period, sheet, match_state, response_cache, data_version):
    lock = threading.Lock()
    float_cache: dict = {}
    pair_cache: dict = {}

    # ------------------------------------------------------------------ shared helpers
    def latest_run(s, run_id):
        run = s.get(Run, run_id)
        if not run or run.status != "completed":
            raise HTTPException(409, "Choose a completed run.")
        newest = s.query(Run.id).filter(Run.status == "completed").order_by(Run.id.desc()).first()
        if newest and newest[0] != run.id:
            raise HTTPException(409, f"Run #{newest[0]} is the latest completed run. Choose it before saving changes.")
        return run

    inflight: dict = {}

    def keep(cache, key, build, ttl, size):
        """Cache with single flight: when two requests ask for the same expensive result at once, one builds it and the other waits for it."""
        def fresh():
            hit = cache.get(key)
            return hit[1] if hit and time.monotonic() - hit[0] < ttl else None
        with lock:
            value = fresh()
            gate = None if value is not None else inflight.setdefault((id(cache), key), threading.Lock())
        if value is not None:
            return value
        with gate:
            with lock:
                value = fresh()
            if value is not None:
                return value
            value = build()
            with lock:
                while len(cache) >= size:
                    cache.pop(min(cache, key=lambda k: cache[k][0]))
                cache[key] = (time.monotonic(), value)
                inflight.pop((id(cache), key), None)
            return value

    # ------------------------------------------------------------------ FLOAT
    def float_full(s, p):
        run, lo, hi, st = p
        key = (run.id, lo, hi, st, match_state(s))

        def build():
            grid = floats.build_float_grid(sheet(s, p), cfg().raw)
            return floats.with_remarks(grid, floats.float_remarks_for_range(s, lo, hi, st))
        return keep(float_cache, key, build, 120, 6).copy()

    def float_view(full: pd.DataFrame, view: str) -> pd.DataFrame:
        if view == "high":
            out = full[full["high_float"]]
        elif view == "weekend":
            out = full[full["is_auto"]]
        elif view == "all":
            out = full
        else:                                   # the work queue: high float and no remark at all, auto or manual
            out = full[(full["high_float"]) & (full["remark"] == "")]
        return out.sort_values("business_date", ascending=False).reset_index(drop=True)

    def float_tiles(full: pd.DataFrame) -> dict:
        """'Today' is the last loaded business date of the period (rule 8: no hardcoded date). The unremarked count and the longest
        run are whole-period figures: they describe the backlog of explaining, not one day."""
        if full.empty:
            return {}
        last = sorted(full["business_date"].unique())[-1]
        today_high = full[(full["business_date"] == last) & (full["high_float"])]
        unremarked = full[(full["high_float"]) & (full["remark"] == "")]
        longest = full.loc[full["days_held_high"].idxmax()]
        return {"as_of": last, "stores_above": int(today_high["store"].nunique()),
                "float_above": round(float(today_high["float_amount"].sum()), 2),
                "high_no_remark": int(len(unremarked)),
                "longest": {"days": int(longest["days_held_high"]), "store": str(longest["store"]),
                            "through": str(longest["business_date"])} if int(longest["days_held_high"]) > 0 else None}

    @app.get(prefix + "/float")
    def float_rows(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db), view: Literal["unremarked", "high", "weekend", "all"] = "unremarked",
                   offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
        return cached_read(response_cache, data_version, request, s, "float", lambda: _float_rows(s, p, view, offset, limit), run_id=p[0].id)

    def _float_rows(s, p, view, offset, limit):
        full = float_full(s, p)
        if full.empty:
            return {"rows": [], "total": 0, "tiles": {}, "quality": {"negative_n": 0, "negative_value": 0.0, "defect_b_n": 0, "defect_b_value": 0.0}}
        shown = float_view(full, view)
        neg = floats.negative_float_rows(full)
        dq_n, dq_v = source.defect_b_summary(s, p[0].id, p[1], p[2], p[3])
        return {"rows": clean(shown.iloc[offset:offset + limit]), "total": int(len(shown)), "tiles": clean(float_tiles(full)),
                "quality": {"negative_n": int(len(neg)), "negative_value": round(float(neg["float_amount"].sum()), 2) if len(neg) else 0.0,
                            "defect_b_n": int(dq_n), "defect_b_value": round(float(dq_v), 2)}}

    @app.get(prefix + "/float/data-quality")
    def float_quality(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "float/data-quality", lambda: _float_quality(s, p), run_id=p[0].id)

    def _float_quality(s, p):
        """Negative float (a deposit above the opening: catch-up or misdated) and credits exceeding deposits (Defect B). Neither is floored
        or hidden (rule 4); the pickup codes and slip numbers come from the CMS slips the run stored, never from a raw file."""
        run, lo, hi, st = p
        full = float_full(s, p)
        negative = floats.negative_float_rows(full) if not full.empty else pd.DataFrame()
        slips = pd.DataFrame(s.query(CmsSlip.row_type, CmsSlip.dep_date, CmsSlip.store, CmsSlip.pickup_code, CmsSlip.slip_no)
                             .filter(CmsSlip.run_id == run.id, CmsSlip.dep_date >= str(lo), CmsSlip.dep_date <= str(hi)).all(),
                             columns=["TYPE", "DEPDATE", "store", "PICKUPPOINTCODE", "SLIPNO"])
        defect_b = source.data_quality_rows(sheet(s, p), slips)
        return {"negative": clean(negative), "defect_b": clean(defect_b)}

    @app.get(prefix + "/float/history")
    def float_history(store: str, business_date: date, u=Depends(signed_in), s=Depends(db)):
        return clean(floats.float_remark_history(s, store, business_date.isoformat()))

    @app.get(prefix + "/float/template")
    def float_template(u=Depends(signed_in)):
        return Response(_xlsx(floats.upload_template().iloc[0:0]), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="float_remark_template.xlsx"'})

    @app.post(prefix + "/float/upload")
    def float_upload(file: UploadFile = File(...), confirm: bool = Query(False), p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        """Every row is validated against the period's float grid and NOTHING is applied until confirm=true; a rejected row is never applied."""
        name = (file.filename or "").lower()
        try:
            frame = pd.read_csv(file.file, dtype=str) if name.endswith(".csv") else pd.read_excel(file.file, dtype=str)
        except Exception as exc:  # noqa: BLE001 - the real reason is the useful answer
            raise HTTPException(422, f"Could not read the file: {type(exc).__name__}: {exc}")
        if len(frame) > 20000:
            raise HTTPException(422, "A float upload may hold at most 20,000 rows.")
        full = float_full(s, p)
        try:
            preview = floats.preview_upload(frame, full)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        result = {"rows": clean(preview.as_frame()), "accepted": len(preview.accepted), "rejected": len(preview.rejected), "applied": 0, "failed": []}
        if confirm:
            if not preview.accepted:
                raise HTTPException(422, "No row is acceptable; nothing was applied.")
            applied, failed = floats.apply_upload(s, preview, u.display_name)
            result["applied"] = len(applied)
            result["failed"] = [{"row": r.row_number, "store": r.store, "business_date": r.business_date, "why": why} for r, why in failed]
            with lock:
                float_cache.clear()
        return result

    @app.get(prefix + "/float/export")
    def float_export(p=Depends(period), u=Depends(signed_in), s=Depends(db), view: Literal["unremarked", "high", "weekend", "all"] = "unremarked"):
        run, lo, hi, st = p
        shown = float_view(float_full(s, p), view)
        result = build_export(shown, ExportMeta(run_id=run.id, run_timestamp=run.started_at, date_from=lo, date_to=hi,
                                                filters={"store": store_scope.label(st).capitalize(), "show": view}, title="Float"))
        mime = "text/csv" if result.fmt == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return Response(result.data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{result.filename}"'})

    # ------------------------------------------------------------------ SUMMARY TABLES
    @app.get(prefix + "/summary/tables")
    def summary_tables(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "summary/tables", lambda: _summary_tables(s, p), run_id=p[0].id)

    def _summary_tables(s, p):
        """The two two-sided controls made visible - bills and transactions - from the ONE MatchOverview the old Summary and Exceptions tiles read."""
        run, lo, hi, st = p
        ov = q.match_overview(s, run.id, lo, hi, st)
        return clean({"bills": ov.bills, "bills_ok": ov.bills_ok, "bills_difference": ov.bills_difference,
                      "bills_agree": ov.bills_agree_with_exceptions, "exception_bills_n": ov.exception_bills_n,
                      "merged_bill_lines": ov.merged_bill_lines, "txns": dataclasses.asdict(ov.txns), "txns_ok": ov.txns_ok,
                      "txns_difference": ov.txns_difference, "unmapped_agrees": ov.unmapped_agrees_with_exceptions,
                      "exception_txns_n": ov.exception_txns_n, "merged_txn_rows": ov.merged_txn_rows})

    # ------------------------------------------------------------------ STORE TASKS ON THE SUMMARY (2026-12-03)
    # The table the old Summary carried between the cash cards and the bills / transactions block: live store tasks by type, each opening onto
    # its stores. The engines are the Store Task page's own (`store_tasks.type_summary`, `store_task_summary.type_frame`), so the figures cannot differ.
    def _task_filters(p):
        return {"date_from": p[1], "date_to": p[2], "store": p[3]}

    @app.get(prefix + "/summary/task-types")
    def summary_task_types(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "summary/task-types", lambda: _summary_task_types(s, p), run_id=p[0].id)

    def _summary_task_types(s, p):
        filters = _task_filters(p)
        label_to_type = {label: kind for kind, label in tasks.TYPE_LABEL.items()}
        rows = []
        for rec in tasks.type_summary(s, date.today(), **filters).itertuples(index=False):
            kind = label_to_type[rec[0]]
            stores_n = (tasks._filtered(s, today=date.today(), statuses=tasks.LIVE_STATUSES, types=[kind], **filters)
                        .with_entities(func.count(func.distinct(StoreTask.store))).scalar() or 0)
            # a float is a balance, not an amount owed: it has no single value to total, so the parent row shows a dash (as the old Summary did)
            rows.append({"type": kind, "label": rec[0], "stores": int(stores_n), "tasks": int(rec[1]),
                         "value": None if kind == tasks.HIGH_FLOAT else round(float(rec[2]), 2),
                         "amount": round(float(rec[2]), 2)})   # the figure itself, for a screen that shows the float too (Store Task)
        return clean({"rows": rows})

    @app.get(prefix + "/summary/task-stores")
    def summary_task_stores(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "summary/task-stores", lambda: _summary_task_stores(s, p), run_id=p[0].id)

    def _summary_task_stores(s, p):
        """One row per store: for each of the three task types, (open tickets, volume) - LIVE tasks only, the Store Task tab's store-wise summary."""
        frame = task_summary.summary_frame(s, date.today(), statuses=tasks.LIVE_STATUSES, **_task_filters(p))
        groups = [{"type": kind, "label": label} for kind, label in task_summary.GROUPS]
        rows = []
        for rec in frame.itertuples(index=False):
            # [Store code, g1 tickets, g1 volume, g2 tickets, g2 volume, g3 tickets, g3 volume] in GROUPS order
            rows.append({"store": rec[0], "cells": [[int(rec[1 + 2 * i]), round(float(rec[2 + 2 * i]), 2)] for i in range(len(groups))]})
        total = [[sum(r["cells"][i][0] for r in rows), round(sum(r["cells"][i][1] for r in rows), 2)] for i in range(len(groups))]
        # aging (days since the task's business date): the oldest task per store and how many tasks fall in each bucket
        ages = task_aging.aging_by_store(s, date.today(), statuses=tasks.LIVE_STATUSES, **_task_filters(p))
        empty = {"oldest": 0, "buckets": [0] * len(task_aging.AGING_BUCKETS)}
        for r in rows:
            r["aging"] = ages.get(r["store"], empty)
        aging_total = {"oldest": max([r["aging"]["oldest"] for r in rows], default=0),
                       "buckets": [sum(r["aging"]["buckets"][i] for r in rows) for i in range(len(task_aging.AGING_BUCKETS))]}
        return clean({"groups": groups, "rows": rows, "total": total, "aging_buckets": [b[0] for b in task_aging.AGING_BUCKETS], "aging_total": aging_total})

    @app.get(prefix + "/summary/exception-strip")
    def summary_exception_strip(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "summary/exception-strip", lambda: _summary_exception_strip(s, p), run_id=p[0].id)

    def _summary_exception_strip(s, p):
        """The red strip above the Summary cards and the Exceptions tab badge: three store counts, never added to each other (CLAUDE.md 6.9a)."""
        run, lo, hi, st = p
        threshold = float((cfg().raw.get("exception_strip") or {}).get("cash_short_threshold", DEFAULT_CASH_SHORT_THRESHOLD))
        # a store counts when its NET Cashier Short/Excess over the period is a shortage worse than the threshold
        short = [-v for v in cash_short_net_by_store(lo, hi, st).values() if v < -threshold]
        live = lambda query: q._apply_exception_filters(query, lo, hi, st, open_only=False).filter(Exception_.status.in_(LIVE))   # noqa: E731
        stores_n, lines_n, amount = live(s.query(func.count(func.distinct(Exception_.store)), func.count(Exception_.id),
                                                 func.coalesce(func.sum(Exception_.amount), 0.0))
                                         ).filter(Exception_.type.in_(BILL_TYPES)).one()
        open_n = live(s.query(func.count(Exception_.id))).scalar() or 0
        cms = tasks._filtered(s, today=date.today(), statuses=tasks.LIVE_STATUSES, types=[tasks.CMS_NOT_DONE], date_from=lo, date_to=hi, store=st)
        cms_stores, cms_tasks = cms.with_entities(func.count(func.distinct(StoreTask.store)), func.count(StoreTask.id)).one()
        return clean({"cash_short_excess": {"stores": len(short), "net_shortage": round(sum(short), 2), "threshold": threshold},
                      "bills_pending": {"stores": int(stores_n or 0), "lines": int(lines_n or 0), "amount": round(float(amount or 0.0), 2)},
                      "others": {"stores": int(cms_stores or 0), "tasks": int(cms_tasks or 0), "label": tasks.TYPE_LABEL[tasks.CMS_NOT_DONE]},
                      "open_exceptions": int(open_n)})

    @app.get(prefix + "/summary/task-types/{task_type}")
    def summary_task_type_stores(task_type: str, request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "summary/task-types/{task_type}",
                           lambda: _summary_task_type_stores(s, p, task_type), task_type=task_type, run_id=p[0].id)

    def _summary_task_type_stores(s, p, task_type):
        if task_type not in tasks.TYPES:
            raise HTTPException(404, "Unknown task type.")
        frame = task_summary.type_frame(s, date.today(), task_type, **_task_filters(p))
        rows = [{"store": r[0], "tickets": int(r[1]), "volume": round(float(r[2]), 2)} for r in frame.itertuples(index=False)]
        return clean({"type": task_type, "label": tasks.TYPE_LABEL[task_type], "group": dict(task_summary.GROUPS)[task_type], "rows": rows,
                      "total_tickets": sum(r["tickets"] for r in rows), "total_volume": round(sum(r["volume"] for r in rows), 2)})

    @app.get(prefix + "/summary/controls")
    def summary_controls(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "summary/controls", lambda: _summary_controls(s, p), run_id=p[0].id)

    def _summary_controls(s, p):
        """The eight lettered controls stored by the run (never recomputed from a raw file) and the run's own data notes."""
        run = s.get(Run, p[0].id)
        static = source.load_static(run)
        if static is None:
            return {"controls": [], "notes": ["This run predates the stored controls; re-run to produce them."], "unresolved_pickups": []}
        return {"controls": [{"key": k, "what": w, "holds": bool(h), "detail": d} for k, w, h, d in static["controls"]],
                "notes": [str(n) for n in static["notes"]], "unresolved_pickups": clean(static["unresolved_pickups"])}

    @app.get(prefix + "/summary/by-date")
    def summary_by_date(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "summary/by-date", lambda: _summary_by_date(s, p), run_id=p[0].id)

    def _summary_by_date(s, p):
        """One row per business date, all stores consolidated, plus TOTAL - columns A..N. Each date opens onto its stores (by-date/{day})."""
        frame = sheet(s, p)
        by_date = ss.summarise_by_date(frame)
        bad = ss.verify_date_rows_equal_store_sums(frame, by_date)
        return {"rows": clean(by_date), "date_check": clean(bad)}

    SHEET_KEYS = ["total_sale", "digital_sale", "digital_received", "digital_receivable", "opening_balance", "cash_sale", "cash_deposit",
                  "cash_received", "cash_receivable", "cash_expense_income", "closing_balance"]

    @app.get(prefix + "/summary/by-date/stores")
    def summary_by_date_stores(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        """Every store-day row of the period in ONE answer, for "Expand all" (one request per date was why it was capped at 31 dates). Compact: the
        column names once, then [date, store, 11 figures] per row, oldest date first and stores in code order, the same figures `by-date/{day}` gives."""
        def compute():
            frame = sheet(s, p)
            frame = frame[frame["date"] != "TOTAL"] if "date" in frame else frame
            frame = frame.sort_values(["date", "store"])
            body = frame[["date", "store"] + SHEET_KEYS].copy()
            body[SHEET_KEYS] = body[SHEET_KEYS].fillna(0).astype(float)
            return {"columns": SHEET_KEYS, "rows": body.values.tolist()}
        return cached_read(response_cache, data_version, request, s, "summary/by-date/stores", compute, run_id=p[0].id)

    @app.get(prefix + "/summary/by-date/export")
    def summary_by_date_export(p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        """The table on screen as the audited five-tab workbook (CLAUDE.md 6.9d), built from the SAME rows the screen shows (`sheet`, the stored
        store-day aggregate with the live digital received) and the controls / excluded types the run stored - never the slow raw rebuild. Exact
        rupees (not crores), live formulas, text ids."""
        from mop_reco.store_sheet_export import build_workbook
        run = s.get(Run, p[0].id)
        static = source.load_static(run)
        if static is None:
            raise HTTPException(409, "This run predates the stored controls; re-run it before exporting.")
        frame = sheet(s, p)
        excluded, contribution = static["excluded"], static["contribution"]
        if p[3]:
            if "store" in excluded:
                excluded = excluded[store_scope.mask(excluded["store"], p[3])].copy()
            if "store" in contribution:
                contribution = contribution[store_scope.mask(contribution["store"], p[3])].copy()
        checks = ss.SheetChecks(controls=[ss.Control(key=k, what=w, holds=bool(h), detail=str(d)) for k, w, h, d in static["controls"]])
        label = f"{p[0].id} ({store_scope.label(p[3])}; Checks cover the whole run)" if p[3] else p[0].id
        data = build_workbook(frame, ss.summarise_by_date(frame), excluded, run_id=label, run_timestamp=p[0].started_at, date_from=p[1], date_to=p[2],
                              checks=checks, summary_by_store=ss.summarise_by_store(frame), grand_total=ss.grand_total_row(frame),
                              contribution=contribution, other_types=static["other_types"])
        return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="store-wise-by-date_{p[1]}_{p[2]}.xlsx"'})

    @app.get(prefix + "/summary/by-date/{day}")
    def summary_day(day: date, request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        def compute():
            frame = sheet(s, p)
            return {"rows": clean(frame[frame["date"] == day.isoformat()].sort_values("store"))}
        return cached_read(response_cache, data_version, request, s, "summary/by-date/{day}", compute, day=day.isoformat(), run_id=p[0].id)

    @app.get(prefix + "/summary/matched")
    def summary_matched(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
        def compute():
            run, lo, hi, st = p
            rows, total = q.matched_bills_page(s, run.id, lo, hi, st, limit=limit, offset=offset)
            return {"rows": clean(rows), "total": int(total)}
        return cached_read(response_cache, data_version, request, s, "summary/matched", compute, run_id=p[0].id)

    @app.get(prefix + "/summary/matched/export")
    def summary_matched_export(p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        run, lo, hi, st = p
        frame = q.matched_bills_export(s, run.id, lo, hi, st)
        result = build_export(frame, ExportMeta(run_id=run.id, run_timestamp=run.started_at, date_from=lo, date_to=hi,
                                                filters={"store": store_scope.label(st).capitalize()}, value_column="amount", title="Matched bills"))
        mime = "text/csv" if result.fmt == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return Response(result.data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{result.filename}"'})

    # ------------------------------------------------------------------ EXCEPTIONS: bills and transactions, with pairing
    def pairing_state(s, run_id):
        """ONE global assignment over the whole open population (a transaction is suggested to at most one bill, 6.20). Cached on exactly
        what can change it: the run, the active manual matches, the refunds and the open exception population."""
        active = s.query(func.count(ManualMatch.id)).filter(ManualMatch.lifecycle == "active").scalar() or 0
        top = s.query(func.max(ManualMatch.id)).scalar() or 0
        refunds = s.query(func.count(TransactionRefund.id)).scalar() or 0
        live = s.query(func.count(Exception_.id), func.max(Exception_.id)).filter(
            Exception_.type.in_(tuple(BILL_TYPES) + ("unmapped_gateway_transaction",)), Exception_.status.in_(LIVE)).one()
        key = (run_id, int(active), int(top), int(refunds), int(live[0] or 0), int(live[1] or 0))

        def build():
            pool = ep.unmapped_pool(s)
            bills = ep.open_population(s, run_id)
            minutes, days = ep.window_settings(cfg().raw)
            return pool, bills, ep.assign(bills, pool, minutes, days, ep.mop_family(cfg().raw))
        return keep(pair_cache, key, build, 300, 3)

    def statuses_of(status: str) -> tuple:
        if status == "all":
            return ("open", "under_investigation", "closed", "auto_resolved")
        return (status,) if status else LIVE

    @app.get(prefix + "/exceptions/bills")
    def exception_bills(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                        status: str = "", sort: str = q.DEFAULT_EXCEPTION_SORT):
        return cached_read(response_cache, data_version, request, s, "exceptions/bills",
                           lambda: _exception_bills(s, p, offset, limit, status, sort), run_id=p[0].id)

    def _exception_bills(s, p, offset, limit, status, sort):
        run, lo, hi, st = p
        statuses = statuses_of(status)
        page_df, total, value = q.exception_page(s, lo, hi, st, BILL_TYPES, statuses, limit=limit, offset=offset, sort=sort)
        frame = et.bill_frame(s, run.id, page_df)
        summary = None
        if not frame.empty and set(statuses) <= set(LIVE):          # suggestions only for work that is still open
            _pool, bills, assignment = pairing_state(s, run.id)
            frame, _cands = et.add_pairing(frame, assignment)
            frame["cluster"] = [assignment.ambiguous.get(k) for k in frame["exception_key"]]
            frame["pair_kind"] = [assignment.kind.get(k, "") for k in frame["exception_key"]]
            summary = ep.count_summary(bills, assignment)
        return {"rows": clean(frame), "total": total, "value": round(value, 2), "pairing": clean(summary)}

    @app.get(prefix + "/exceptions/transactions")
    def exception_transactions(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                               status: str = "", sort: str = q.DEFAULT_EXCEPTION_SORT):
        return cached_read(response_cache, data_version, request, s, "exceptions/transactions",
                           lambda: _exception_transactions(s, p, offset, limit, status, sort), run_id=p[0].id)

    def _exception_transactions(s, p, offset, limit, status, sort):
        run, lo, hi, st = p
        page_df, total, value = q.exception_page(s, lo, hi, st, TXN_TYPES, statuses_of(status), limit=limit, offset=offset, sort=sort)
        return {"rows": clean(et.txn_frame(s, page_df)), "total": total, "value": round(value, 2)}

    @app.get(prefix + "/exceptions/{kind}/export")
    def exception_table_export(kind: Literal["bills", "transactions"], p=Depends(period), u=Depends(signed_in), s=Depends(db), status: str = "",
                               sort: str = q.DEFAULT_EXCEPTION_SORT):
        """The WHOLE filtered table, never the page on screen. Bills carry the same suggestions the screen shows (one global assignment)."""
        run, lo, hi, st = p
        statuses = statuses_of(status)
        if kind == "bills":
            live = set(statuses) <= set(LIVE)
            assignment = pairing_state(s, run.id)[2] if live else None
            cols = et.bill_columns(pairing=live, screen=False)

            def shape(f):
                framed = et.bill_frame(s, run.id, f)
                return et.add_pairing(framed, assignment)[0] if assignment is not None else framed
            frame = q.exception_export(s, lo, hi, st, BILL_TYPES, statuses, sort=sort, transform=shape)
            title = "Exception bills"
        else:
            cols = et.TXN_COLUMNS
            frame = q.exception_export(s, lo, hi, st, TXN_TYPES, statuses, sort=sort, transform=lambda f: et.txn_frame(s, f))
            title = "Exception transactions"
        frame = et.export_view(frame, cols, title)
        result = build_export(frame, ExportMeta(run_id=run.id, run_timestamp=run.started_at, date_from=lo, date_to=hi,
                                                filters={"store": store_scope.label(st).capitalize(), "show": status or "Open and under investigation"},
                                                value_column="amount", title=title))
        mime = "text/csv" if result.fmt == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return Response(result.data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{result.filename}"'})

    @app.get(prefix + "/exceptions/{kind}/template")
    def exception_table_template(kind: Literal["bills", "transactions"], u=Depends(signed_in)):
        """The blank upload file: the table's own columns (sheet 1, the one that is read) and a 'How to fill' sheet. Column names only - no data."""
        out = BytesIO()
        opts = {"options": {"strings_to_formulas": False, "strings_to_urls": False}}
        with pd.ExcelWriter(out, engine="xlsxwriter", engine_kwargs=opts) as w:
            frame = tu.template_frame(kind)
            frame.to_excel(w, index=False, sheet_name="Exception " + kind)
            w.sheets["Exception " + kind].set_column(0, max(len(frame.columns) - 1, 0), 18, w.book.add_format({"num_format": "@"}))
            how = tu.template_instructions(kind)
            how.to_excel(w, index=False, sheet_name="How to fill")
            w.sheets["How to fill"].set_column(0, 0, 28)
            w.sheets["How to fill"].set_column(1, 1, 110, w.book.add_format({"text_wrap": True}))
        return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="exception_{kind}_upload_template.xlsx"'})

    @app.post(prefix + "/exceptions/{kind}/upload")
    def exception_table_upload(kind: Literal["bills", "transactions"], file: UploadFile = File(...), run_id: int = Form(...),
                               confirm: bool = Form(False), expect_accepted: int = Form(-1), u=Depends(signed_in), s=Depends(db)):
        """The table's own export, filled in (CLAUDE.md 6.23). Every upload is CHECKED first and returns each row's verdict with its
        reasons; nothing is written unless `confirm` is true. A TRANSACTIONS file is ALL OR NOTHING (one rejected row applies nothing); a BILLS file applies the rows that
        passed and leaves the rest open (6.53). Everything accepted is written in one database transaction. The file is validated again at apply time, so a transaction claimed since the preview is
        refused rather than trusted from the earlier check. No override exists on this route."""
        latest_run(s, run_id)
        name = str(file.filename or "")
        if not name.lower().endswith((".xlsx", ".csv")):
            raise HTTPException(422, "Choose the table's export, as an XLSX or CSV file.")
        content = file.file.read(20 * 1024 * 1024 + 1)
        file.file.close()
        if len(content) > 20 * 1024 * 1024:
            raise HTTPException(413, "The file is larger than 20 MB.")
        expected = et.bill_columns(pairing=True, screen=False) if kind == "bills" else list(et.TXN_COLUMNS)
        try:
            frame = tu.read_table_file(content, name, expected)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        preview = tu.preview_bills(s, run_id, frame) if kind == "bills" else tu.preview_txns(s, run_id, frame)
        accepted, rejected, ignored = len(preview.accepted), len(preview.rejected), len(preview.ignored)
        result = {"kind": kind, "file": name, "rows_in_file": preview.total_rows, "accepted": accepted, "rejected": rejected, "ignored": ignored,
                  "summary": preview.summary_line("transaction" if kind == "bills" else "bill, refund or change"),
                  "actions": {a: sum(1 for r in preview.accepted if a in r.kind.split("+")) for a in ("match", "refund", "remark")},
                  "can_apply": preview.can_apply, "applied": False,
                  "rows": clean(preview.as_frame().query("verdict != 'ignore'").sort_values("verdict", ascending=False, kind="stable"))}
        if confirm:
            if expect_accepted != accepted:
                raise HTTPException(409, f"The file now checks differently ({accepted} acceptable rows, {expect_accepted} when you reviewed it). Check it again.")
            if not preview.can_apply:
                raise HTTPException(422, f"{rejected} row(s) are rejected, so nothing is applied. Fix them and upload the file again." if accepted or kind != "bills" else "No row of this file passed, so there is nothing to apply.")
            try:
                counts = tu.apply_preview(s, preview, u.display_name, name)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            result.update(applied=True, counts=counts)
        return result

    def gateway_of(pool: pd.DataFrame, ref: str):
        hits = pool[pool["txn_ref"].astype(str) == ref] if len(pool) else pool
        if hits.empty:
            raise HTTPException(422, f"Transaction {ref} was not found in the Paytm, Axis or Bajaj data.")
        if hits["gateway"].nunique() > 1:
            raise HTTPException(422, f"Transaction {ref} is held by more than one gateway - not guessed.")
        return str(hits["gateway"].iloc[0]).lower(), float(hits["amount"].iloc[0])

    def open_bill(s, run_id, number):
        bill, is_open, why = mm.find_bill_for_match(s, run_id, number)
        if bill is None or not is_open:
            raise HTTPException(422, why or f"Bill {number} is not an open bill.")
        return bill

    @app.post(prefix + "/exceptions/match")
    def exception_match(data: PairMatch, u=Depends(signed_in), s=Depends(db)):
        """Typing the transaction id IS the match (2026-10-28): a clean, unused, same-store, exact-amount SUCCESS transaction is recorded at
        once; two ids that add up to the bill are one split match; one id typed against two bills that add up to it is one shared payment.
        Anything that does not validate is refused WITH its reasons - this route never records an override."""
        latest_run(s, data.run_id)
        bill = open_bill(s, data.run_id, data.bill_no)
        t1, t2 = mm._clean_ref(data.txn1) or "", mm._clean_ref(data.txn2) or ""
        if data.shared_bill_nos:
            if not t1 or t2:
                raise HTTPException(422, "A shared payment takes exactly one transaction id.")
            others = [open_bill(s, data.run_id, n) for n in data.shared_bill_nos if n != data.bill_no]
            if not others:
                raise HTTPException(422, "Name the other bill the same transaction paid.")
            bills = [bill] + others
            pool = mm.targeted_pool_many([t1])
            gateway, _ = gateway_of(pool, t1)
            v = mm.validate_shared(s, bills, gateway, t1, pool)
            if not v.ok or v.case != mm.CASE_CLEAN:
                raise HTTPException(422, "These bills cannot be matched to " + t1 + " as one payment: " + " | ".join(v.problems or ["not a clean match"]))
            mm.record_shared(s, bills, gateway, t1, MATCH_REASON, u.display_name, v, source="inline")
            return {"ok": True, "message": f"Matched {' + '.join(b['bill_no'] for b in bills)} to {t1} ({gateway}) as one shared payment."}
        if t1 and t2:
            pool = mm.targeted_pool_many([t1, t2])
            g1, a1 = gateway_of(pool, t1)
            g2, a2 = gateway_of(pool, t2)
            v = mm.validate_split(s, bill, [(g1, t1), (g2, t2)], pool)
            if not v.ok or v.case != mm.CASE_CLEAN:
                raise HTTPException(422, "The two transactions cannot be matched: " + " | ".join(v.problems or ["not a clean split"]))
            mm.record(s, bill, g1, t1, MATCH_REASON, u.display_name, v, source="inline", second={"gateway": g2, "txn_ref": t2, "amount": a2})
            return {"ok": True, "message": f"Matched {bill['bill_no']} to {t1} + {t2} (split payment, {a1:,.2f} + {a2:,.2f})."}
        ref = t1 or t2
        if not ref:
            raise HTTPException(422, "Enter a transaction id.")
        pool = mm.targeted_pool_many([ref])
        v = mm.validate_by_id(s, bill, ref, gateway_pool=pool)
        if not v.ok or v.case != mm.CASE_CLEAN:
            hint = ""
            txn = v.txn or {}
            if txn and float(txn.get("amount") or 0) > float(bill["amount"]) + 0.005 and str(txn.get("store") or "") == str(bill["store"]):
                hint = " If this one transaction paid two bills, match them together as a shared payment."
            elif any("amount" in str(x).lower() for x in (v.problems or [])):
                hint = " If the bill was paid in two parts, enter the second transaction as well."
            raise HTTPException(422, f"{ref} cannot be matched to {bill['bill_no']}: " + " | ".join(v.problems or ["not a clean match"]) + hint)
        mm.record(s, bill, v.gateway, ref, MATCH_REASON, u.display_name, v, source="inline")
        return {"ok": True, "message": f"Matched {bill['bill_no']} to {ref} ({v.gateway})."}

    @app.post(prefix + "/exceptions/txn-match")
    def exception_txn_match(data: TxnMatch, u=Depends(signed_in), s=Depends(db)):
        """A transaction closed by typing the bill it paid - validated exactly as the by-bill match is."""
        latest_run(s, data.run_id)
        ref = mm._clean_ref(data.transaction_id) or ""
        pool, _bills, _a = pairing_state(s, data.run_id)
        hit = pool[(pool["txn_id"] == ref) & (pool["gateway"] == data.gateway.lower())]
        if hit.empty:
            raise HTTPException(409, "That transaction is no longer an open unmapped transaction. Refresh the page.")
        t = hit.iloc[0]
        bill = open_bill(s, data.run_id, data.bill_no)
        txn_pool = pd.DataFrame([{"gateway": t["gateway"], "txn_ref": ref, "business_date": t["date"], "store": t["store"], "amount": float(t["amount"]),
                                  "status": "SUCCESS", "txn_type": "ACQUIRING", "payment_mode": None}])
        v = mm.validate(s, bill, t["gateway"], ref, txn_pool)
        if not v.ok or v.case != mm.CASE_CLEAN:
            raise HTTPException(422, f"{ref} cannot be matched to {bill['bill_no']}: " + " | ".join(v.problems or ["not a clean match"]))
        mm.record(s, bill, t["gateway"], ref, TXN_MATCH_REASON, u.display_name, v, source="inline")
        return {"ok": True, "message": f"Matched {ref} to {bill['bill_no']}."}

    def cluster_members(s, run_id, cid):
        pool, bills, assignment = pairing_state(s, run_id)
        cluster = assignment.clusters.get(cid)
        if cluster is None:
            raise HTTPException(404, "That cluster no longer exists. Refresh the page.")
        b = bills[bills["bill_key"].isin(cluster["bills"])].sort_values(["time", "bill_no"])
        t = pool[pool["txn_id"].isin(cluster["txns"])].sort_values(["time", "txn_id"])
        return b, t

    @app.get(prefix + "/exceptions/clusters/{cid}")
    def cluster_detail(cid: int, run_id: int, request: Request, u=Depends(signed_in), s=Depends(db)):
        # run_id is a plain query parameter here (no `period`): it is in the key explicitly and through the full query string
        return cached_read(response_cache, data_version, request, s, "exceptions/clusters/{cid}", lambda: _cluster_detail(s, cid, run_id),
                           run_id=run_id, cid=cid)

    def _cluster_detail(s, cid, run_id):
        """An ambiguous cluster: N bills and M transactions of one store and amount that cannot be told apart. Listed, never guessed."""
        b, t = cluster_members(s, run_id, cid)
        return {"bills": clean(b[["bill_no", "date", "time", "mop", "store", "amount"]]),
                "transactions": clean(t[["txn_id", "gateway", "date", "time", "store", "amount"]]),
                "can_pair": bool(len(b) == len(t) and len(b) > 0)}

    @app.post(prefix + "/exceptions/clusters/{cid}/pair")
    def cluster_pair(cid: int, data: ClusterPair, u=Depends(signed_in), s=Depends(db)):
        """N bills and N transactions of one store and amount: pair them in time order. The amounts are equal, so no figure moves; each
        pair is validated and recorded as an ordinary manual match."""
        latest_run(s, data.run_id)
        b, t = cluster_members(s, data.run_id, cid)
        if len(b) != len(t) or b.empty:
            raise HTTPException(422, "The counts differ, so this cannot be paired as a set. Match each bill by hand.")
        done, failed = 0, []
        for brow, trow in zip(b.itertuples(), t.itertuples()):
            bill = {"business_date": brow.date, "store": brow.store, "bill_no": brow.bill_no, "mop": brow.mop, "amount": float(brow.amount)}
            v = mm.validate_by_id(s, bill, trow.txn_id, gateway_pool=pd.DataFrame([{
                "gateway": trow.gateway, "txn_ref": trow.txn_id, "business_date": trow.date, "store": trow.store, "amount": trow.amount,
                "status": "SUCCESS", "txn_type": "ACQUIRING", "payment_mode": None}]))
            if not v.ok:
                failed.append({"bill_no": brow.bill_no, "why": " | ".join(v.problems)})
                continue
            try:
                mm.record(s, bill, v.gateway, trow.txn_id, MATCH_REASON, u.display_name, v, source="inline")
                done += 1
            except (ValueError, LookupError) as exc:
                s.rollback()
                failed.append({"bill_no": brow.bill_no, "why": str(exc)})
        return {"paired": done, "of": int(len(b)), "failed": failed}

    @app.get(prefix + "/exceptions/second-open")
    def second_open(request: Request, p=Depends(period), u=Depends(signed_in), s=Depends(db)):
        return cached_read(response_cache, data_version, request, s, "exceptions/second-open", lambda: _second_open(s, p), run_id=p[0].id)

    def _second_open(s, p):
        """Bills a person matched with ONE transaction that still have another unmapped transaction of the same store and amount nearby: a
        possible duplicate payment. The bill stays closed; a person decides (refund it, or find the second bill)."""
        pool, _bills, _a = pairing_state(s, p[0].id)
        minutes, days = ep.window_settings(cfg().raw)
        return {"rows": clean(ep.second_transaction_still_open(s, pool, days))}
