"""Proves the per-file parse cache (CLAUDE.md 6.61) on REAL files: for every file of a source, the cached read must be
identical to a cold parse, cell by cell and dtype by dtype - and it reports what the cache saves.

    python scripts/verify_parse_cache.py                      # the files the configuration finds (production layout)
    python scripts/verify_parse_cache.py --root "D:\\MOP_Reco"  # the numbered folders under another checkout
    python scripts/verify_parse_cache.py --only paytm_settlement axis_edc

Read-only on the raw files. The cache is written to a throw-away folder, never to warehouse/ - unless --warm, which fills
the REAL cache (warehouse/_parse_cache) so the next run finds every file already parsed (use it once after an upgrade, with no
run in progress). Exit code 0 only when
every file that was cached reads back identical; a file that could not be cached (and says why) is reported, not hidden."""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from mop_reco import ingest, parse_cache          # noqa: E402
from mop_reco.config import load_config          # noqa: E402

SOURCES = {
    "paytm_settlement": ("2. Settlement reports/Paytm", (".zip",)),
    "axis_edc": ("2. Settlement reports/Axis", (".xlsx", ".xlsb", ".csv", ".zip")),
    "bajaj": ("2. Settlement reports/Bajaj Pay", (".xlsx", ".xlsb", ".csv", ".zip")),
}


def files_for(config, source, root):
    if root is None:
        return sorted(config.source_status(source).files)
    base = Path(root) / SOURCES[source][0]
    out = []
    for d in [base] + [p for p in base.iterdir() if p.is_dir()] if base.exists() else []:
        out += [p for p in d.iterdir() if p.is_file() and p.suffix.lower() in SOURCES[source][1] and not p.name.startswith("~$")]
    return sorted(out)


def builder(config, source, fp, mtime):
    if source == "paytm_settlement":
        enc = config.encoding_for("paytm_settlement")
        return lambda: ingest._parse_paytm_zip(fp, enc, mtime), f"{ingest.PARSE_CACHE_VERSION[source]}|{enc}"
    if source == "axis_edc":
        return (lambda: (ingest._read_axis_edc_file(fp, mtime), {})), ingest.PARSE_CACHE_VERSION[source]
    if source == "bajaj":
        return (lambda: (ingest._read_bajaj_file(fp, mtime), {})), ingest.PARSE_CACHE_VERSION[source]
    raise SystemExit(f"{source} is not cached")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=None, help="a folder holding the numbered source folders (default: the configuration)")
    ap.add_argument("--only", nargs="*", default=list(SOURCES))
    ap.add_argument("--warm", action="store_true", help="write the real cache instead of a throw-away one")
    args = ap.parse_args()
    config = load_config()
    bad = 0
    tot_cold = tot_warm = 0.0
    scratch = None if args.warm else tempfile.TemporaryDirectory(prefix="parse_cache_check_")
    tmp = ingest._parse_cache_root() if args.warm else scratch.name
    if True:
        for source in args.only:
            for fp in files_for(config, source, args.root):
                mtime = datetime.fromtimestamp(fp.stat().st_mtime)
                build, version = builder(config, source, fp, mtime)
                t = time.time(); cold, _, hit0 = parse_cache.load_or_build(tmp, source, fp, version, build); t_cold = time.time() - t
                t = time.time(); warm, _, hit1 = parse_cache.load_or_build(tmp, source, fp, version, build); t_warm = time.time() - t
                if cold is None or not len(cold):
                    print(f"{source:17s} {fp.name[:48]:48s} no rows - nothing to cache"); continue
                if not hit1:
                    bad += 1
                    print(f"{source:17s} {fp.name[:48]:48s} {len(cold):>9,} rows  NOT CACHED (see the warning above) cold {t_cold:.1f}s")
                    continue
                try:
                    parse_cache._identical(cold, warm)
                    verdict = "identical"
                except AssertionError as exc:
                    bad += 1; verdict = f"DIFFERENT: {str(exc)[:120]}"
                tot_cold += t_cold; tot_warm += t_warm
                print(f"{source:17s} {fp.name[:48]:48s} {len(cold):>9,} rows  cold {t_cold:6.1f}s  cached {t_warm:5.1f}s  {verdict}")
    if scratch is not None:
        scratch.cleanup()
    print(f"\nTOTAL cold {tot_cold:.0f}s -> cached {tot_warm:.0f}s   problems: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
