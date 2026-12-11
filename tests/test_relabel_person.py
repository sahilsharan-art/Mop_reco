"""scripts/relabel_person.py: changes only the exact name in the 'who did it' columns, saves the old values, and can undo."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from mop_reco.db import get_engine, get_session, init_db  # noqa: E402


def _run(args, db):
    env = {**os.environ, "MOP_RECO_DB": str(db), "MOP_AUTH": "off"}
    env.pop("MOP_DATABASE_URL", None)
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "relabel_person.py"), *args], capture_output=True, text=True, env=env, cwd=ROOT)
    return r.returncode, r.stdout + r.stderr


def _names(db):
    s = get_session(get_engine(db))
    try:
        return sorted(r[0] for r in s.connection().execute(text("SELECT updated_by FROM app_settings")))
    finally:
        s.close()


def test_relabel_dry_run_then_apply_then_undo(tmp_path):
    db = tmp_path / "t.db"
    s = get_session(init_db(get_engine(db)))
    for key, who in (("a", "Aditi Agarwal"), ("b", " aditi agarwal "), ("c", "Someone Else")):
        s.connection().execute(text("INSERT INTO app_settings (key, value, updated_at, updated_by) VALUES (:k,'1','2026-12-01',:w)"), {"k": key, "w": who})
    s.connection().execute(text("INSERT INTO auth_events (at, username, event, detail) VALUES ('2026-12-01','aditi.agarwal','login_ok','Aditi Agarwal')"))
    s.commit()
    s.close()

    code, out = _run(["--from", "Aditi Agarwal", "--to", "BANKING"], db)
    assert code == 0 and "DRY RUN" in out and "app_settings.updated_by: 2" in out
    assert "BANKING" not in _names(db)                                        # a dry run changes nothing

    code, out = _run(["--from", "Aditi Agarwal", "--to", "BANKING", "--apply"], db)
    assert code == 0, out
    assert _names(db) == ["BANKING", "BANKING", "Someone Else"]               # exact name only, whatever the case / spaces
    s = get_session(get_engine(db))
    assert s.connection().execute(text("SELECT detail FROM auth_events")).scalar() == "Aditi Agarwal"     # the security trail is never touched
    s.close()

    backup = sorted((ROOT / "logs").glob("relabel_*.csv"))[-1]
    try:
        code, out = _run(["--undo", str(backup)], db)
        assert code == 0, out
        assert _names(db) == [" aditi agarwal ", "Aditi Agarwal", "Someone Else"]     # every old value is back, byte for byte
    finally:
        backup.unlink()
