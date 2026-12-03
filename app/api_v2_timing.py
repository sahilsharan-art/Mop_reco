"""Server timing for the V2 API: a `Server-Timing` header on every response and a JSON-lines log of slow requests (plus a deterministic
1-in-20 sample of the others), keyed by ROUTE TEMPLATE (`/tasks/{task_id}/history`, never `/tasks/7/history`) so the report groups
like with like. Measures how long the app takes to produce the response headers; it changes no figure and no response body. Logging
never raises into a request."""
import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable

log = logging.getLogger(__name__)

SAMPLE_EVERY = 20


def install_timing(app, log_path: Path, slow_ms: int = 500) -> None:
    """Add the timing middleware to `app` (call before the first request, as `create_app` does)."""
    log_path = Path(log_path)
    lock = threading.Lock()
    counter = [0]
    warned = [False]

    def write(entry: dict) -> None:
        try:
            with lock:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open('a', encoding='utf-8') as fh:
                    fh.write(json.dumps(entry) + '\n')
        except Exception:                                   # a full disk or a missing share must never fail a request
            if not warned[0]:
                warned[0] = True
                log.warning('V2 timing log %s cannot be written; timings are no longer recorded', log_path, exc_info=True)

    @app.middleware('http')
    async def timing(request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - started) * 1000.0
        response.headers['Server-Timing'] = f'app;dur={ms:.1f}'
        try:
            with lock:
                counter[0] += 1
                sampled = counter[0] % SAMPLE_EVERY == 0
            if ms >= slow_ms or sampled:
                route = request.scope.get('route')
                try:
                    size = int(response.headers.get('content-length', 0) or 0)
                except ValueError:
                    size = 0
                write({'t': datetime.now().isoformat(timespec='seconds'),
                       'route': getattr(route, 'path', None) or '<unmatched>',
                       'method': request.method, 'ms': round(ms, 1), 'status': response.status_code, 'bytes': size})
        except Exception:
            log.warning('V2 timing entry could not be built', exc_info=True)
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
