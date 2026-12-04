"""A version-keyed, single-flight, in-process response cache for the V2 read routes (2026-12-03, page-speed plan task 3).

ASSUMPTION - ONE WORKER. The cache lives in the memory of the one uvicorn worker the V2 API runs as (deploy/README_DEPLOY.md). Two
workers would each hold their own copy and a write handled by one would not invalidate the other; do not raise the worker count
without replacing this with a shared store.

How a stale figure is prevented:
  * `DataVersion.current(session)` is a short digest of: the latest COMPLETED run id, an in-process write `epoch`, the manual-match
    state (the same tuple the sheet cache is keyed on) and the refund (count, max id). An entry is served only when the version it was
    stored under equals the caller's current version, and only while younger than the TTL.
  * `DataVersion.bump()` raises the epoch. `create_app` calls it after EVERY successful write that goes through this API (any non-GET
    request that returns < 400 and is not a sign-in / sign-out): remarks, store replies, master edits, uploads, matches, refunds, runs.
  * API writes, uploads, runs started here and manual matches / refunds invalidate THROUGH THE DATA VERSION at once; the TTL (15 minutes by
    default since 2026-12-04, measured on production: a 2-minute life made nearly every visit a cold compute) therefore bounds only changes made
    OUTSIDE this API - a script, the Streamlit dashboard, a run in another process, which do not bump the epoch. A new completed run is still
    seen within the version memo (its id is in the version).
  * The version itself is memoised for 2 seconds (it runs several queries, ~125 ms against the remote PostgreSQL, on every request). `bump()`
    clears the memo, so a write made through this API is visible to the very next read; a change made outside the API is picked up within 2 s.
  * The window between a write's COMMIT and the epoch bump (the bump happens when the response is returned) is accepted: a read arriving in
    that instant can still hit the old entry, once; the bump then makes every later read recompute.
  * Writes under `/api/mop/auth/*` (sign-in, sign-out, password change) do NOT bump the epoch: they change no cached figure, and bumping
    would empty the cache every time anyone signs in.

The key of a cached read is `cache_key(...)`: route, today's date (the task Age / Overdue columns change at midnight, rule 8: no hardcoded
date), the full sorted query string (run, dates, store, region, cluster, status, sort, paging, search) and any path parameter.

Single flight: concurrent callers with the same key and version wait for the one computing and receive its result. If the computing
caller RAISES, the exception goes to that caller only, nothing is stored, and the waiting callers retry. An error is never cached.

At most `max_items` entries (default 120) are kept. They are COUNTED, not sized: payloads of `/drill/p/*` (and the full store-day sheet pages) can be
large, so the count is deliberately modest.

The payload is cached by reference, already `clean()`ed; a hit returns the very object a miss returned, so a hit and a miss serialise
to the same bytes. Callers must not mutate it."""
from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from datetime import date
from typing import Any, Callable

from sqlalchemy import func

from mop_reco.db import Run, TransactionRefund


def _today() -> str:
    """Today's date as ISO text. One place, so a test can move the clock without touching `datetime`."""
    return date.today().isoformat()


def latest_run_id(session) -> int | None:
    """The newest COMPLETED run, or None when there is none."""
    value = session.query(func.max(Run.id)).filter(Run.status == "completed").scalar()
    return int(value) if value is not None else None


class DataVersion:
    """What the cached answers depend on. `match_state_fn(session)` is the manual-match state tuple already used by the sheet cache."""

    def __init__(self, match_state_fn: Callable[[Any], Any], clock: Callable[[], float] = time.monotonic, memo_seconds: float = 2.0):
        self._match_state = match_state_fn
        self._clock = clock
        self.memo_seconds = memo_seconds
        self._lock = threading.Lock()
        self.epoch = 0
        self._memo: tuple | None = None                     # (taken_at, epoch, version)

    def bump(self) -> None:
        with self._lock:
            self.epoch += 1
            self._memo = None                               # a write is visible to the very next read

    def current(self, session) -> str:
        now = self._clock()
        with self._lock:
            epoch = self.epoch
            memo = self._memo
            if memo is not None and memo[1] == epoch and now - memo[0] < self.memo_seconds:
                return memo[2]
        refunds = session.query(func.count(TransactionRefund.id), func.max(TransactionRefund.id)).one()
        parts = (latest_run_id(session) or 0, epoch, self._match_state(session), (int(refunds[0] or 0), int(refunds[1] or 0)))
        version = hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()[:16]
        with self._lock:
            if self.epoch == epoch:                         # a bump while we computed means this value may already be stale: do not keep it
                self._memo = (now, epoch, version)
        return version


class _Flight:
    __slots__ = ("event", "value", "failed")

    def __init__(self):
        self.event = threading.Event()
        self.value = None
        self.failed = False


class ResponseCache:
    def __init__(self, ttl_seconds: float = 900, max_items: int = 120, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl_seconds
        self.max_items = max_items
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict = OrderedDict()          # key -> (version, stored_at, value)
        self._flights: dict = {}                            # (key, version) -> _Flight

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def get_or_compute(self, key: tuple, version: str, compute: Callable[[], Any]) -> Any:
        flight_key = (key, version)
        while True:
            with self._lock:
                entry = self._entries.get(key)
                if entry is not None:
                    if entry[0] == version and self._clock() - entry[1] < self.ttl:
                        return entry[2]
                    del self._entries[key]                  # another version, or too old: dropped
                flight = self._flights.get(flight_key)
                leader = flight is None
                if leader:
                    flight = self._flights[flight_key] = _Flight()
            if leader:
                try:
                    value = compute()
                except BaseException:
                    with self._lock:
                        self._flights.pop(flight_key, None)
                    flight.failed = True
                    flight.event.set()
                    raise
                with self._lock:
                    self._entries[key] = (version, self._clock(), value)
                    self._entries.move_to_end(key)
                    while len(self._entries) > self.max_items:
                        self._entries.popitem(last=False)
                    self._flights.pop(flight_key, None)
                flight.value = value
                flight.event.set()
                return value
            flight.event.wait()
            if not flight.failed:
                return flight.value
            # the one computing failed: nothing was stored; go round again and compute (or wait for whoever now does)


def cache_key(request, route_name: str, run_id: int | None = None, **path_params) -> tuple:
    """`run_id` is the run the route RESOLVED (period's `p[0].id`): a run can complete between that resolution and the version being read, so the
    version alone could file the old run's figures under the new version. Two runs therefore never share an entry."""
    return (route_name, _today(), run_id, tuple(sorted(request.query_params.multi_items())), tuple(sorted((k, str(v)) for k, v in path_params.items())))


def cached_read(cache: ResponseCache, versioner: DataVersion, request, session, route_name: str, compute: Callable[[], Any],
                run_id: int | None = None, **path_params):
    """Serve a read route from the cache. `compute` is the route's own body, unchanged; an exception it raises is never stored."""
    return cache.get_or_compute(cache_key(request, route_name, run_id, **path_params), versioner.current(session), compute)
