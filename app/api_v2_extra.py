"""The two uploads of the Streamlit Upload page that were not on the V2 Upload screen (2026-12-01): the store master with Cluster and Region
(CLAUDE.md 6.46) and the Customer Refund workbook (6.45).

Both are the dashboard's own engines behind a stage / check / confirm flow: the file is saved once in uploads_staging/<token>/ (nothing is
read into the database), CHECKED (a preview, no writes except the one upload-history line, as the dashboard does), and only the confirm call
records anything. The confirm call never trusts the preview the browser holds: it re-reads the staged file and judges it again, so a refund
claimed since, or a store master edited since, is seen. The person signed in is the operator (CLAUDE.md 6.40).
"""
from __future__ import annotations

import json
import secrets
import shutil
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
from fastapi import Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from mop_reco import masters_db
from mop_reco import refunds as rf
from mop_reco import store_master_file as smf
from mop_reco import uploads as up

STAGING_DIR_NAME = "uploads_staging"
STAGE_MAX_AGE_S = 6 * 3600
MAX_BYTES = 50 * 1024 * 1024          # a store master or a refund workbook is a few hundred KB; this is a generous ceiling


class StoreMasterSave(BaseModel):
    token: str = Field(min_length=8, max_length=64, pattern=r"^[0-9a-f]+$")
    confirm_removed: bool = False


class RefundRecord(BaseModel):
    token: str = Field(min_length=8, max_length=64, pattern=r"^[0-9a-f]+$")


def register(app, *, db, signed_in, cfg, clean, prefix):
    def staging_root() -> Path:
        root = Path(cfg().base_dir) / STAGING_DIR_NAME
        root.mkdir(parents=True, exist_ok=True)
        return root

    def sweep(root: Path) -> None:
        now = time.time()
        for d in root.iterdir():
            try:
                if d.is_dir() and now - d.stat().st_mtime > STAGE_MAX_AGE_S:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                continue

    async def stage(file: UploadFile, kind: str, suffixes: tuple, user) -> tuple:
        original = Path(file.filename or "upload").name
        suffix = Path(original).suffix.lower()
        if suffix not in suffixes:
            raise HTTPException(422, f"Choose a {' or '.join(suffixes)} file.")
        root = staging_root()
        sweep(root)
        token = secrets.token_hex(16)
        folder = root / token
        folder.mkdir()
        try:
            path = folder / original                       # the original name is kept: the upload history and the dashboard use it
            size = 0
            with path.open("wb") as dest:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise HTTPException(413, "The file is larger than 50 MB, which is not a store master or a refund workbook.")
                    dest.write(chunk)
            (folder / "meta.json").write_text(json.dumps({"kind": kind, "by": user.display_name, "original": original, "size": size,
                                                           "staged_at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
            return token, path, original, size
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        finally:
            await file.close()

    def staged(token: str, kind: str, user) -> tuple:
        folder = staging_root() / token
        meta_path = folder / "meta.json"
        if not meta_path.exists():
            raise HTTPException(404, "This file is no longer waiting (checked files are kept for a few hours). Choose it again.")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("kind") != kind or meta.get("by") != user.display_name:
            raise HTTPException(403, "This file was not checked by you for this purpose.")
        return folder, folder / meta["original"], meta

    # ------------------------------------------------------------------ store master (Cluster and Region)
    def store_master_preview(session, path: Path, name: str) -> dict:
        """The dashboard panel's logic, as data. `saveable` is whether the rules allow saving now; `rows`/`merge` are never sent back."""
        parsed = smf.parse(path, name)
        out = {"ok": bool(parsed.ok), "errors": list(parsed.errors), "warnings": list(parsed.warnings[:10]), "mode": parsed.mode,
               "header_row": parsed.header_row, "saveable": False}
        if not parsed.ok:
            return out
        current = masters_db.current_rows(session, "store")
        save_rows, merge = parsed.rows, None
        if parsed.mode == "merge":
            merge = smf.merge_into_current(parsed.rows, current)
            save_rows = merge["merged"]
            out["merge"] = {"applied": merge["applied"], "not_in_master": list(merge["not_in_master"]), "closed": list(merge["closed"])}
        info = smf.summary(save_rows)
        diff = smf.compare(save_rows, current)
        fp = lambda rows: masters_db._fingerprint([masters_db._clean_row("store", r) for r in rows])  # noqa: E731
        out["already"] = fp(save_rows) == fp(current)
        out["summary"] = {"stores": info["stores"], "clusters": info["clusters"], "regions": info["regions"], "per_region": info["per_region"],
                          "per_cluster": info["per_cluster"], "closed": list(info.get("closed") or []),
                          "no_region": list(info["no_region"]), "no_cluster": list(info["no_cluster"]),
                          "clusters_in_several_regions": info["clusters_in_several_regions"]}
        out["diff"] = {"added": diff["added"], "removed": diff["removed"], "renamed": diff["renamed"],
                       "cluster_region_changed": len(diff["cluster_region_changed"]), "unchanged": diff["unchanged"]}
        candidate = masters_db.validate("store", save_rows, current)
        out["rule_errors"] = list(candidate.errors[:6])
        out["rule_warnings"] = list(candidate.warnings[:6])
        out["saveable"] = bool(candidate.ok) and not out["already"]
        out["_save_rows"], out["_parsed"] = save_rows, parsed
        return out

    @app.post(prefix + "/uploads/store-master/check")
    async def store_master_check(file: UploadFile = File(...), u=Depends(signed_in), s=Depends(db)):
        if not masters_db.in_database(s):
            raise HTTPException(409, "The masters are read from workbooks on this machine, so an uploaded store master would not be used. "
                                     "This upload works where the masters are held in the database (production).")
        token, path, original, size = await stage(file, "store_master", (".xlsx", ".csv"), u)
        try:
            preview = store_master_preview(s, path, original)
        except Exception as exc:  # noqa: BLE001 - shown with its reason; nothing was read into the database
            shutil.rmtree(staging_root() / token, ignore_errors=True)
            raise HTTPException(422, f"The file could not be read: {exc}") from exc
        preview.pop("_save_rows", None)
        preview.pop("_parsed", None)
        if not preview["ok"]:
            shutil.rmtree(staging_root() / token, ignore_errors=True)
        return clean({"token": token if preview["ok"] else None, "file": original, "size_bytes": size, **preview})

    @app.post(prefix + "/uploads/store-master/save")
    def store_master_save(data: StoreMasterSave, u=Depends(signed_in), s=Depends(db)):
        folder, path, meta = staged(data.token, "store_master", u)
        preview = store_master_preview(s, path, meta["original"])
        if not preview["ok"]:
            raise HTTPException(422, "The file no longer passes the check: " + "; ".join(preview["errors"][:3]))
        if preview["already"]:
            raise HTTPException(409, "This file is already saved as the store master - there is nothing to save.")
        if not preview["saveable"]:
            raise HTTPException(422, "The store master rules refuse this file: " + "; ".join(preview.get("rule_errors", [])[:6]))
        if preview["diff"]["removed"] and not data.confirm_removed:
            raise HTTPException(422, f"{len(preview['diff']['removed'])} store(s) of the current master are not in this file and would be removed. "
                                     "Tick the confirmation first.")
        info, parsed, save_rows = preview["summary"], preview["_parsed"], preview["_save_rows"]
        note = f"uploaded {meta['original']}: cluster and region ({info['stores']} stores, {len(info['regions'])} regions)"
        try:
            version, created, _ = masters_db.save_version(s, "store", save_rows, u.display_name, note, source_kind="upload",
                                                          meta={"source_file": meta["original"], "sha256": parsed.sha256, "uploaded_by": u.display_name})
        except masters_db.MasterEditError as exc:
            s.rollback()
            raise HTTPException(422, f"Nothing was saved: {exc}") from exc
        up.note_store_master_upload(s, meta["original"], meta["size"], info["stores"], u.display_name,
                                    f"store master version #{version.id} saved by {u.display_name}: {info['stores']} stores, "
                                    f"{len(info['regions'])} regions, {info['clusters']} clusters" if created
                                    else f"no change - the file matches the current store master (checked by {u.display_name})")
        shutil.rmtree(folder, ignore_errors=True)
        return {"version": version.id, "created": bool(created), "stores": info["stores"], "regions": len(info["regions"])}

    # ------------------------------------------------------------------ customer refunds
    def judge(s, folder: Path):
        frame, files = rf.read_refund_folder(str(folder))
        if frame.empty:
            raise HTTPException(422, "No refund lines found. The header row needs Transaction No, Zoho ID, Name, Store Code, Tran Date, Process Date and Amt.")
        return frame, files, rf.preview_folder(s, frame)

    def counts(judged: pd.DataFrame) -> dict:
        ok = judged[judged["verdict"] == "apply"]
        return {"recorded": int((judged["verdict"] == "recorded").sum()), "ready": int(len(ok)), "ready_value": float(ok["txn_amount"].sum()),
                "held": int((judged["verdict"] == "hold").sum())}

    @app.post(prefix + "/uploads/refunds/check")
    async def refunds_check(file: UploadFile = File(...), u=Depends(signed_in), s=Depends(db)):
        token, path, original, size = await stage(file, "refunds", (".xlsx",), u)
        folder = path.parent
        try:
            try:
                frame, files, judged = judge(s, folder)
            except HTTPException:
                raise
            except Exception as exc:  # noqa: BLE001 - shown with its reason; nothing was read
                raise HTTPException(422, f"The workbook could not be read: {exc}") from exc
            up.note_refund_workbook(s, original, size, frame, judged, u.display_name)       # the history keeps one line per workbook
            ok = judged[judged["verdict"] == "apply"]
            hold = judged[judged["verdict"] == "hold"]
            noted = ok[ok["notes"].fillna("").str.len() + ok["extra_remark"].fillna("").str.len() > 0]
            return clean({"token": token, "file": original, "size_bytes": size, "read": files, **counts(judged),
                          "noted": noted[["file_row", "transaction_no", "store_code", "store_used", "zoho_no", "notes", "extra_remark"]].to_dict("records"),
                          "held_rows": hold[["file", "file_row", "transaction_no", "store_code", "zoho_no", "customer_name", "amount_file",
                                             "txn_amount", "why"]].to_dict("records")})
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    @app.post(prefix + "/uploads/refunds/record")
    def refunds_record(data: RefundRecord, u=Depends(signed_in), s=Depends(db)):
        folder, path, meta = staged(data.token, "refunds", u)
        frame, files, judged = judge(s, folder)                    # judged AGAIN now: anything claimed since the check is held
        c = counts(judged)
        if not c["ready"]:
            raise HTTPException(409, "Nothing is ready to record: every line is already recorded or held.")
        try:
            n = rf.apply_folder(s, judged, u.display_name)
        except Exception as exc:  # noqa: BLE001 - one database transaction: nothing was recorded
            s.rollback()
            raise HTTPException(422, f"Nothing was recorded: {exc}") from exc
        up.note_refund_workbook(s, meta["original"], meta["size"], frame, judged, u.display_name, recorded=int(n), recorded_value=c["ready_value"])
        shutil.rmtree(folder, ignore_errors=True)
        return {"recorded": int(n), "value": c["ready_value"], "held": c["held"]}
