"""Apply a filled Exception-bills sheet (bill_no, Txn 1 / Amount 1, optional Txn 2 / Amount 2) as manual matches, every row validated first.

    python scripts/apply_matched_sheet.py "C:\\path\\sheet.xlsx"            # DRY RUN: validates and prints, writes nothing
    python scripts/apply_matched_sheet.py "C:\\path\\sheet.xlsx" --apply --by "Name"

Each row is checked exactly as the screen's own paste is (CLAUDE.md 6.9b, 6.23, 6.26): the bill exists and is open in the latest completed run, the typed date / store / MOP /
amount agree with the bill, every transaction is found, SUCCESS / ACQUIRING, in the bill's store, and not already used; one transaction must equal the bill to the paisa; two (a split)
must be different and sum to the bill exactly. A transaction named by two rows of the file is refused for both. A row that does not pass is left open and listed with its reason.
With --apply the rows that passed are recorded in ONE database transaction as one batch (source 'upload', reversible as a unit); nothing is applied when --apply is absent.
"""
import argparse
import sys
from collections import defaultdict
from pathlib import Path

import openpyxl
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from mop_reco import io_, manual_match as mm, table_upload as tu, upload_prefetch as up  # noqa: E402
from mop_reco import refunds as rf  # noqa: E402
from mop_reco.db import ManualMatchBatch, Run, get_engine, get_session  # noqa: E402

EPS = 0.005


def read_sheet(path: str) -> list:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    wb.close()
    head = [str(h).strip() for h in rows[0]]
    need = ["bill_no", "Txn 1"]
    for n in need:
        if n not in head:
            sys.exit(f"the sheet has no '{n}' column (header seen: {head})")
    return [dict(zip(head, r)) for r in rows[1:] if any(c not in (None, "") for c in r)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("sheet")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--by", default="")
    args = ap.parse_args()
    if args.apply and not args.by.strip():
        sys.exit("--apply needs --by (who is applying)")

    records = read_sheet(args.sheet)
    session = get_session(get_engine())
    run_id = session.query(Run.id).filter(Run.status == "completed").order_by(Run.id.desc()).limit(1).scalar()
    print(f"latest completed run: #{run_id}; {len(records)} rows in the sheet")

    legs_of = []
    for r in records:
        legs = [io_.clean_ref(r.get("Txn 1")) or ""]
        t2 = io_.clean_ref(r.get("Txn 2")) or ""
        if t2:
            legs.append(t2)
        legs_of.append([x for x in legs if x])
    uses = defaultdict(list)
    bill_rows = defaultdict(list)
    for i, (r, legs) in enumerate(zip(records, legs_of), start=2):
        for l in legs:
            uses[l].append(i)
        bill_rows[str(r.get("bill_no", "")).strip()].append(i)

    refs = sorted({l for legs in legs_of for l in legs})
    accepted, refused = [], []
    pools = tu._Pools(session, refs)
    with up.prefetch(session, run_id, bill_nos=[str(r.get("bill_no", "")).strip() for r in records], refs=refs):
        for i, (r, legs) in enumerate(zip(records, legs_of), start=2):
            bill_no = str(r.get("bill_no", "")).strip()
            why = []
            if not legs:
                refused.append((i, bill_no, "", "no transaction on the row"))
                continue
            if len(bill_rows[bill_no]) > 1:
                why.append(f"bill {bill_no} is on more than one row of the file")
            for l in legs:
                if len(uses[l]) > 1:
                    why.append(f"transaction {l} is on rows {', '.join(map(str, uses[l]))} of the file")
            bill, is_open, why_not = mm.find_bill_for_match(session, run_id, bill_no)
            if bill is None or not is_open:
                why.append(why_not or "the bill is not open")
            else:
                typed = rf.parse_refund_date(r.get("date"))
                if typed and typed != str(bill["business_date"]):
                    why.append(f"the sheet says date {r.get('date')} but the bill is dated {bill['business_date']}")
                for fld, key in (("store", "store"), ("mop", "mop")):
                    if str(r.get(fld, "") or "").strip() and str(r.get(fld)).strip() != str(bill[key]):
                        why.append(f"the sheet says {fld} {r.get(fld)} but the bill is {bill[key]}")
                amt = tu._num(r.get("amount"))
                if amt is not None and abs(amt - float(bill["amount"])) > EPS:
                    why.append(f"the sheet says amount {amt:,.2f} but the bill is {float(bill['amount']):,.2f}")
            validation, gateways = None, []
            if not why:
                if len(legs) == 1:
                    validation = mm.validate_by_id(session, bill, legs[0], gateway_pool=pools.for_ref(legs[0]))
                    gateways = [validation.gateway]
                else:
                    pool = pd.concat([pools.for_ref(l) for l in legs], ignore_index=True)
                    for l in legs:
                        hit = mm.identify_gateway(session, bill["business_date"], l, pool)
                        gateways.append(hit.gateway if hit.found else None)
                    if not all(gateways):
                        why.append("a transaction of the split was not found in exactly one gateway")
                    else:
                        validation = mm.validate_split(session, bill, list(zip(gateways, legs)), pool)
                if validation is not None and (not validation.ok or validation.case != mm.CASE_CLEAN):
                    why.extend(validation.problems or ["not a clean match"])
                # the amounts the sheet states for each leg must be what the gateway holds
                if validation is not None and not why:
                    held = [validation.txn] + ([validation.txn2] if len(legs) == 2 else [])
                    for k, h in enumerate(held, start=1):
                        said = tu._num(r.get(f"Amount {k}"))
                        if said is not None and h and abs(said - float(h.get("amount") or 0)) > EPS:
                            why.append(f"the sheet says Amount {k} {said:,.2f} but the gateway holds {float(h['amount']):,.2f}")
            if why:
                refused.append((i, bill_no, " + ".join(legs), " | ".join(dict.fromkeys(why))))
            else:
                accepted.append((i, bill, legs, gateways, validation))

    print(f"\nPASS {len(accepted)} (Rs {sum(float(b['amount']) for _, b, *_ in accepted):,.2f}) - exact {sum(1 for a in accepted if len(a[2]) == 1)}, split {sum(1 for a in accepted if len(a[2]) == 2)}")
    for i, bill, legs, gw, v in accepted:
        lag = f"  [{v.date_lag_note}]" if getattr(v, "date_lag_note", None) else ""
        print(f"  row {i}: {bill['store']} {bill['bill_no']} Rs {float(bill['amount']):,.2f} <- {' + '.join(f'{g}:{l}' for g, l in zip(gw, legs))}{lag}")
    print(f"\nLEFT OPEN {len(refused)}")
    for i, b, t, w in refused:
        print(f"  row {i}: {b} {t} -> {w}")

    if not args.apply:
        print("\nDRY RUN - nothing was written.")
        return 0
    if not accepted:
        print("nothing to apply")
        return 0
    from datetime import datetime
    try:
        batch = ManualMatchBatch(created_at=datetime.now(), operator=args.by, source="upload", file_name=Path(args.sheet).name,
                                 rows_submitted=len(records), rows_accepted=len(accepted), rows_rejected=len(refused),
                                 note="filled exception-bills sheet (exact and split rows), each row validated first")
        session.add(batch)
        session.flush()
        for i, bill, legs, gw, v in accepted:
            second = None
            if len(legs) == 2:
                second = {"gateway": gw[1], "txn_ref": legs[1], "amount": float(v.txn2["amount"])}
            mm.record(session, bill, gw[0], legs[0], tu.TABLE_UPLOAD_REASON_CODE, args.by, v, note=f"sheet {Path(args.sheet).name} row {i}",
                      batch=batch, source="upload", commit=False, second=second)
        session.commit()
    except Exception:
        session.rollback()
        raise
    print(f"\nAPPLIED {len(accepted)} manual matches in batch #{batch.id} by {args.by}. Reverse the whole batch with manual_match.reverse_batch({batch.id}, ...).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
