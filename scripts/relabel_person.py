"""Show a person's name as another name on the records they made (2026-12-08: "Aditi Agarwal" -> "BANKING").

    python scripts/relabel_person.py --from "Aditi Agarwal" --to BANKING            # DRY RUN: counts only, writes nothing
    python scripts/relabel_person.py --from "Aditi Agarwal" --to BANKING --apply    # does it, after saving every old value
    python scripts/relabel_person.py --undo logs/relabel_<stamp>.csv                # puts every old value back

Which columns: ONLY the "who did it" columns listed in TARGETS (remarks, matches, refunds, uploads, runs, tasks, masters, float and CMS remarks,
settings). A cell is changed only when it equals the old name exactly (ignoring case and surrounding spaces) - another person's name, the
till operator on a bill (`r1_bill_lines.created_by`) and anything else are never touched. NOT touched, on purpose:
  * `auth_events` (the append-only sign-in / security trail, CLAUDE.md rule 4) and the `app_users` rows themselves;
  * free text that merely mentions the name (a remark's wording, a run's notes).
Every cell it changes is first written to a CSV (table, key, column, old value) in logs/, so the change is reversible with --undo.
One database transaction: a failure changes nothing. Run through deploy\\run_in_app_env.ps1 on the server.
"""
import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from sqlalchemy import func, select, update  # noqa: E402

from mop_reco.db import Base, get_engine, get_session  # noqa: E402

# (table, columns) - the "who did it" columns.
TARGETS = {
    "app_settings": ["updated_by"],
    "cms_override_events": ["by"],
    "cms_overrides": ["entered_by", "reverted_by"],
    "cms_reco_remark_events": ["remark_by"],
    "cms_reco_remarks": ["remark_by"],
    "float_remark_events": ["remark_by"],
    "float_remarks": ["remark_by"],
    "manual_match_batches": ["operator"],
    "manual_match_events": ["operator"],
    "manual_matches": ["operator", "reversed_by"],
    "master_versions": ["created_by"],
    "refund_events": ["by"],
    "remarks": ["created_by"],
    "runs": ["triggered_by"],
    "store_task_events": ["by"],
    "store_tasks": ["replied_by", "closed_by"],
    "transaction_refunds": ["uploaded_by"],
    "uploaded_files": ["uploaded_by", "deleted_by"],
    "exceptions": ["closed_by"],
}


def _matches(col, names):
    return func.lower(func.trim(col)).in_([n.strip().lower() for n in names])


def _pk_cols(table):
    return list(table.primary_key.columns)


def plan(conn, names):
    """-> list of (table, column, [(pk tuple, old value), ...]) for every cell that would change."""
    out = []
    for tname, cols in TARGETS.items():
        table = Base.metadata.tables.get(tname)
        if table is None:
            continue
        pks = _pk_cols(table)
        for cname in cols:
            if cname not in table.c:
                continue
            col = table.c[cname]
            rows = conn.execute(select(*pks, col).where(_matches(col, names))).all()
            if rows:
                out.append((table, cname, [(tuple(r[:-1]), r[-1]) for r in rows]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="old", action="append", default=[], help="the name to replace (repeat for spellings)")
    ap.add_argument("--to", dest="new")
    ap.add_argument("--apply", action="store_true", help="make the change (default is a dry run)")
    ap.add_argument("--undo", help="a CSV written by an earlier --apply")
    args = ap.parse_args()
    engine = get_engine()
    session = get_session(engine)
    conn = session.connection()

    if args.undo:
        n = 0
        with open(args.undo, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                table = Base.metadata.tables[row["table"]]
                pks = _pk_cols(table)
                keys = row["key"].split("|")
                cond = [pk == (int(k) if pk.type.python_type is int else k) for pk, k in zip(pks, keys)]
                conn.execute(update(table).where(*cond).values({row["column"]: row["old_value"]}))
                n += 1
        session.commit()
        print(f"Put back {n} value(s) from {args.undo}.")
        return 0

    if not args.old or not args.new:
        ap.error("--from and --to are required")
    found = plan(conn, args.old)
    total = sum(len(rows) for _t, _c, rows in found)
    for table, cname, rows in found:
        print(f"{table.name}.{cname}: {len(rows)}")
    print(f"{total} value(s) in {len(found)} column(s) show {', '.join(repr(o) for o in args.old)}.")
    if not args.apply:
        print("DRY RUN - nothing changed. Add --apply to change them (every old value is saved first).")
        return 0
    if not total:
        return 0
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = ROOT / "logs" / f"relabel_{stamp}.csv"
    backup.parent.mkdir(exist_ok=True)
    with open(backup, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["table", "key", "column", "old_value"])
        for table, cname, rows in found:
            for pk, old in rows:
                w.writerow([table.name, "|".join(str(k) for k in pk), cname, old])
    print(f"Old values saved to {backup}")
    for table, cname, rows in found:
        conn.execute(update(table).where(_matches(table.c[cname], args.old)).values({cname: args.new}))
    session.commit()
    after = sum(len(r) for _t, _c, r in plan(session.connection(), args.old))
    print(f"Done: {total} value(s) now show {args.new!r}; {after} still show the old name.")
    return 0 if after == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
