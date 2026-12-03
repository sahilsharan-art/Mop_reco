"""Per-route timing of the V2 API from its slow-request log.

    python scripts/v2_timing_report.py [--log logs/v2_timing.log] [--since 2026-12-03T09:00:00]

The log holds every request by default (if `sample_every` is raised: the slow ones plus a sample, so n is a floor and p50 leans slow); use it to
compare before / after, route by route. Read-only."""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from api_v2_timing import summarise  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=Path, default=ROOT / "logs" / "v2_timing.log")
    ap.add_argument("--since", type=datetime.fromisoformat, default=None, help="ISO datetime; earlier entries are ignored")
    args = ap.parse_args(argv)
    if not args.log.exists():
        print(f"No timing log at {args.log}", file=sys.stderr)
        return 1
    lines = []
    for line in args.log.read_text(encoding="utf-8").splitlines():
        if args.since is not None:
            try:
                if datetime.fromisoformat(json.loads(line)["t"]) < args.since:
                    continue
            except (ValueError, KeyError, TypeError):
                continue
        lines.append(line)
    rows = summarise(lines)
    width = max([len(r["route"]) for r in rows] + [5])
    print(f"{'route'.ljust(width)}  {'n':>6}  {'p50 ms':>9}  {'p95 ms':>9}  {'max ms':>9}")
    for r in rows:
        print(f"{r['route'].ljust(width)}  {r['n']:>6}  {r['p50']:>9.1f}  {r['p95']:>9.1f}  {r['max']:>9.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
