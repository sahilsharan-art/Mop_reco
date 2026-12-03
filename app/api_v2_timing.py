"""Server timing for the V2 API: a `Server-Timing` header on every response and a JSON-lines log, keyed by ROUTE TEMPLATE
(`/tasks/{task_id}/history`, never `/tasks/7/history`) so the report groups like with like. By default EVERY request is logged
(`sample_every=1`); with N > 1 only slow requests plus every Nth request are. The log rotates to `<name>.1` once it passes
MAX_LOG_BYTES. A request whose handler raises is logged with status 500 and the exception propagates unchanged. Measures how long
the app takes to produce the response headers; it changes no figure and no response body. Logging never raises into a request."""
import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable

log = logging.getLogger(__name__)

MAX_LOG_BYTES = 20 * 1024 * 1024


def install_timing(app, log_path: Path, slow_ms: int = 500, sample_every: int = 1) -> None:
    """Add the timing middleware to `app` (call before the first request, as `create_app` does). Logs every request slower than
    `slow_ms` and every `sample_every`-th request (1 = all)."""
    log_path = Path(log_path)
    lock = threading.Lock()
    counter = [0]
    warned = [False]

    def write(entry: dict) -> None:
        try:
            with lock:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                if log_path.exists() and log_path.stat().st_size > MAX_LOG_BYTES:
                    log_path.replace(log_path.with_name(log_path.name + '.1'))
                with log_path.open('a', encoding='utf-8') as fh:
                    fh.write(json.dumps(entry) + '\n')
                warned[0] = False                           # a later failure is a new episode and warns again
        except Exception:                                   # a full disk or a missing share must never fail a request
            if not warned[0]:
                warned[0] = True
                log.warning('V2 timing log %s cannot be written; timings are no longer recorded', log_path, exc_info=True)

    def record(request, started: float, status: int, size: int) -> None:
        try:
            ms = (time.perf_counter() - started) * 1000.0
            with lock:
                counter[0] += 1
                sampled = counter[0] % sample_every == 0
            if ms >= slow_ms or sampled:
                route = request.scope.get('route')
                write({'t': datetime.now().isoformat(timespec='seconds'),
                       'route': getattr(route, 'path', None) or '<unmatched>',
                       'method': request.method, 'ms': round(ms, 1), 'status': status, 'bytes': size})
        except Exception:
            log.warning('V2 timing entry could not be built', exc_info=True)

    @app.middleware('http')
    async def timing(request, call_next):
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except BaseException:
            record(request, started, 500, 0)
            raise
        response.headers['Server-Timing'] = f'app;dur={(time.perf_counter() - started) * 1000.0:.1f}'
        try:
            size = int(response.headers.get('content-length', 0) or 0)
        except ValueError:
            size = 0
        record(request, started, response.status_code, size)
        return response


def _percentile(sorted_values: list, q: float) -> float:
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = q * (len(sorted_values) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def summarise(lines: Iterable[str]) -> list[dict]:
    """Per route: n, p50, p95, max (ms), slowest p95 first. Lines that are not valid timing entries are skipped."""
    by_route: dict[str, list[float]] = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
            by_route.setdefault(str(entry['route']), []).append(float(entry['ms']))
        except (ValueError, KeyError, TypeError):
            continue
    rows = []
    for route, values in by_route.items():
        values.sort()
        rows.append({'route': route, 'n': len(values), 'p50': round(_percentile(values, 0.5), 1),
                     'p95': round(_percentile(values, 0.95), 1), 'max': round(values[-1], 1)})
    rows.sort(key=lambda r: r['p95'], reverse=True)
    return rows
