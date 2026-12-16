"""A per-file cache of what a source reader makes from ONE raw file (CLAUDE.md 6.61).

Why. A run reads every file of a source folder (6.14, 6.25) - April to the latest month - even when only the last
days changed. Parsing the Paytm zips costs ~40 microseconds a row (about 8 minutes on the server for 5.4 M rows), the
Axis / Bajaj / CMS workbooks a few minutes more, and almost all of it was the same answer as yesterday's.

What is cached. The DataFrame a per-file reader returns BEFORE anything that depends on other files or on masters
(overlap resolution between files, store resolution, which are done on every run exactly as before). It is stored as
Parquet under warehouse/_parse_cache/<source>/ with a small JSON beside it carrying the file's own identity.

When it is used. Only when the raw file's path, modified time and size, and the reader's version string, all equal
what was recorded. Anything else - a re-dump, a touched file, a reader change - parses the file again and replaces
the entry. The raw file is never modified (rule 7) and no business date is frozen (rule 2): the cache holds a parse,
not a result, and deleting warehouse/_parse_cache/ only costs time.

Never wrong. Every entry is verified when it is written: it is read straight back and must equal the fresh parse
(same values, same dtypes). A frame Parquet cannot hold faithfully is not cached (and says so in the log), so a hit
is always identical to what the cold parse returned. A cache file that cannot be read, or whose row count differs
from the JSON, is ignored and rebuilt - the cache can only ever cost time, never change a figure.

`MOP_PARSE_CACHE=off` switches it off entirely.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

import pandas as pd

logger = logging.getLogger("mop_reco")


def enabled() -> bool:
    return os.environ.get("MOP_PARSE_CACHE", "on").strip().lower() not in ("off", "0", "false", "no")


def _paths(root: Path, source: str, file_path: Path):
    slug = hashlib.sha1(str(file_path).encode("utf-8"), usedforsecurity=False).hexdigest()[:20]
    d = Path(root) / source
    return d / f"{slug}.parquet", d / f"{slug}.json"


def _signature(file_path: Path, version: str) -> dict:
    st = Path(file_path).stat()
    return {"path": str(file_path), "mtime": st.st_mtime, "size": st.st_size, "parser": version}


def _restore_object_columns(df: pd.DataFrame, dtypes: dict) -> pd.DataFrame:
    """Parquet hands text back as pandas' `str` dtype with NaN for a missing cell; the readers produce plain `object`
    columns holding str or None. Put them back exactly as they were (None, not NaN), using the dtypes recorded when the
    entry was written. Columns that already read back as `object` (dates, times) are left alone."""
    for col, was in dtypes.items():
        if was == "object" and col in df.columns and df[col].dtype != object:
            c = df[col]
            df[col] = c.astype(object).where(c.notna(), None)
    return df


def _identical(a: pd.DataFrame, b: pd.DataFrame) -> None:
    """Raises unless `b` is `a` to the cell: values, dtypes, column order - and, in text columns, None stays None."""
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True), check_dtype=True, check_exact=True)
    for col in a.columns:
        if a[col].dtype == object:
            left = [v is None for v in a[col]]
            right = [v is None for v in b[col]]
            if left != right:
                raise AssertionError(f"column {col!r}: a missing cell is None in one frame and NaN in the other")


def _read(pq: Path, js: Path, sig: dict):
    if not (pq.exists() and js.exists()):
        return None
    try:
        entry = json.loads(js.read_text(encoding="utf-8"))
        if entry.get("sig") != sig:
            return None
        df = _restore_object_columns(pd.read_parquet(pq), entry.get("dtypes") or {})
        if len(df) != entry.get("rows"):
            logger.warning(f"parse cache: {pq.name} holds {len(df)} rows but its entry says {entry.get('rows')} - ignored")
            return None
        return df, entry.get("meta") or {}
    except Exception as exc:                      # unreadable cache is a miss, never a failure
        logger.warning(f"parse cache: {pq.name} could not be read ({exc}) - the file will be parsed again")
        return None


def _store(pq: Path, js: Path, sig: dict, df: pd.DataFrame, meta: dict) -> bool:
    """Write and verify. True only when the stored copy reads back identical to `df`."""
    tmp = pq.with_suffix(".tmp.parquet")
    try:
        pq.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(tmp, index=False)
        dtypes = {c: str(t) for c, t in df.dtypes.items()}
        back = _restore_object_columns(pd.read_parquet(tmp), dtypes)
        _identical(df, back)
    except Exception as exc:
        logger.warning(f"parse cache: {sig['path']} not cached - the stored copy does not read back identical "
                       f"({type(exc).__name__}: {str(exc)[:160]})")
        tmp.unlink(missing_ok=True)
        return False
    try:
        os.replace(tmp, pq)
        js_tmp = js.with_suffix(".tmp.json")
        js_tmp.write_text(json.dumps({"sig": sig, "rows": len(df), "dtypes": dtypes, "meta": meta}, default=str), encoding="utf-8")
        os.replace(js_tmp, js)                    # the entry is written last: a half-written cache is never valid
        return True
    except OSError as exc:
        logger.warning(f"parse cache: {sig['path']} not cached ({exc})")
        return False


def load_or_build(root: Path, source: str, file_path, version: str, build, write: bool = True):
    """(frame, meta, hit). `build()` returns (DataFrame or None, meta dict) - the cold parse of this one file.

    A hit returns the stored frame and meta; a miss builds, and (when `write` and the frame is not empty) stores
    the result for next time. `write` is False under ingest.dry_run(), which must not touch warehouse/."""
    fp = Path(file_path)
    if not enabled():
        df, meta = build()
        return df, meta, False
    pq, js = _paths(root, source, fp)
    sig = _signature(fp, version)
    hit = _read(pq, js, sig)
    if hit is not None:
        return hit[0], hit[1], True
    df, meta = build()
    if write and df is not None and len(df):
        _store(pq, js, sig, df, meta)
    return df, meta, False
