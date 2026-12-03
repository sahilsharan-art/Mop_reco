"""The V2 response cache (page-speed plan task 3): version-keyed, single flight, never serves a figure that a write has changed.
Synthetic data and a temporary SQLite database only (the `setup` / `login` fixtures of test_api_v2)."""
import json
import sys
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api_v2 import setup, login, ORIGIN  # noqa: E402,F401
import api_v2_cache  # noqa: E402
from api_v2_cache import DataVersion, ResponseCache  # noqa: E402
from mop_reco import manual_match as mm  # noqa: E402
from mop_reco import store_task_summary  # noqa: E402
from mop_reco.db import R1BillLine, Run, TransactionRefund  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _counting(monkeypatch, module, name):
    calls = []
    original = getattr(module, name)

    def wrapper(*a, **kw):
        calls.append(1)
        return original(*a, **kw)
    monkeypatch.setattr(module, name, wrapper)
    return calls


# ------------------------------------------------------------------------------------------------ the cache itself

def test_entries_expire_after_the_ttl():
    clock = FakeClock()
    cache = ResponseCache(ttl_seconds=120, clock=clock)
    calls = []
    compute = lambda: calls.append(1) or len(calls)
    assert cache.get_or_compute(('k',), 'v1', compute) == 1
    clock.now += 119
    assert cache.get_or_compute(('k',), 'v1', compute) == 1       # still fresh
    clock.now += 2
    assert cache.get_or_compute(('k',), 'v1', compute) == 2       # past the TTL: recomputed
    assert len(calls) == 2


def test_an_entry_stored_under_another_version_is_dropped_not_served():
    cache = ResponseCache()
    assert cache.get_or_compute(('k',), 'v1', lambda: 'old') == 'old'
    assert cache.get_or_compute(('k',), 'v2', lambda: 'new') == 'new'
    assert len(cache) == 1                                           # the v1 entry is gone
    assert cache.get_or_compute(('k',), 'v1', lambda: 'again') == 'again'


def test_two_concurrent_identical_requests_compute_once():
    cache = ResponseCache()
    started, release = threading.Event(), threading.Event()
    calls = []

    def compute():
        calls.append(1)
        started.set()
        assert release.wait(10)
        return {'answer': 42}

    results = []
    first = threading.Thread(target=lambda: results.append(cache.get_or_compute(('k',), 'v', compute)))
    first.start()
    assert started.wait(10)                                          # the first caller is inside compute
    second = threading.Thread(target=lambda: results.append(cache.get_or_compute(('k',), 'v', compute)))
    second.start()
    second.join(0.3)
    assert second.is_alive()                                         # the second waits, it does not compute
    release.set()
    first.join(10)
    second.join(10)
    assert len(calls) == 1 and results == [{'answer': 42}, {'answer': 42}]


def test_an_exception_in_compute_is_not_cached_and_waiting_callers_retry():
    cache = ResponseCache()
    started, release = threading.Event(), threading.Event()
    attempts = []
    outcome = {}

    def failing():
        attempts.append('leader')
        started.set()
        assert release.wait(10)
        raise RuntimeError('boom')

    def waiter_compute():
        attempts.append('waiter')
        return 'recovered'

    def leader():
        try:
            cache.get_or_compute(('k',), 'v', failing)
        except RuntimeError as exc:
            outcome['leader'] = str(exc)

    def waiter():
        outcome['waiter'] = cache.get_or_compute(('k',), 'v', waiter_compute)

    t1 = threading.Thread(target=leader)
    t1.start()
    assert started.wait(10)
    t2 = threading.Thread(target=waiter)
    t2.start()
    t2.join(0.3)
    assert t2.is_alive()
    release.set()
    t1.join(10)
    t2.join(10)
    assert outcome == {'leader': 'boom', 'waiter': 'recovered'}      # the error reached the leader only
    assert attempts == ['leader', 'waiter']
    assert cache.get_or_compute(('k',), 'v', lambda: 'never') == 'recovered'   # the success is stored, the failure never was


def test_the_oldest_entries_are_evicted_above_max_items():
    cache = ResponseCache(max_items=2)
    for i in range(3):
        cache.get_or_compute((i,), 'v', lambda i=i: i)
    assert len(cache) == 2
    calls = []
    cache.get_or_compute((0,), 'v', lambda: calls.append(1) or 0)
    assert calls == [1]                                              # key 0 was the oldest and is gone


# ------------------------------------------------------------------------------------------------ the routes

def test_second_identical_request_is_served_without_recomputing(setup, monkeypatch):
    c, _ = setup
    login(c)
    calls = _counting(monkeypatch, store_task_summary, 'summary_frame')
    first = c.get('/api/mop/summary/task-stores?store=DEMO-A')
    second = c.get('/api/mop/summary/task-stores?store=DEMO-A')
    assert first.status_code == 200 and second.status_code == 200, first.text
    assert len(calls) == 1 and first.content == second.content


def test_a_write_makes_the_next_read_recompute(setup, monkeypatch):
    c, _ = setup
    h = login(c)
    calls = _counting(monkeypatch, store_task_summary, 'summary_frame')
    c.get('/api/mop/summary/task-stores')
    c.get('/api/mop/summary/task-stores')
    assert len(calls) == 1
    assert c.post('/api/mop/tasks/1', headers=h, json={'action': 'remark', 'text': 'A fictional note'}).status_code == 200
    c.get('/api/mop/summary/task-stores')
    assert len(calls) == 2
    # and the remark is visible through the (re-cached) tasks list, not a stale copy
    rows = c.get('/api/mop/tasks?store=DEMO-A').json()['rows']
    assert rows[0]['HO remark'] == 'A fictional note'


def test_a_failed_write_does_not_clear_the_cache(setup, monkeypatch):
    c, _ = setup
    h = login(c)
    calls = _counting(monkeypatch, store_task_summary, 'summary_frame')
    c.get('/api/mop/summary/task-stores')
    assert c.post('/api/mop/tasks/1', headers=h, json={'action': 'close', 'text': ' '}).status_code == 422
    c.get('/api/mop/summary/task-stores')
    assert len(calls) == 1


def test_signing_in_does_not_clear_the_cache(setup, monkeypatch):
    c, _ = setup
    login(c)
    calls = _counting(monkeypatch, store_task_summary, 'summary_frame')
    c.get('/api/mop/summary/task-stores')
    login(c, 'demo.admin')                                          # a sign-in changes no figure
    c.get('/api/mop/summary/task-stores')
    assert len(calls) == 1


def test_recording_a_manual_match_changes_the_version(setup):
    c, f = setup
    version = c.app.state.data_version
    with f() as s:
        s.add(R1BillLine(run_id=1, business_date='2026-01-01', store='DEMO-A', bill_no='B1', line_seq=1, mop='PAYTM EDC',
                         mop_class='digital', amount=500.0, matched=False, status='x'))
        s.commit()
        before = version.current(s)
        assert version.current(s) == before                          # stable while nothing changes
        bill = {'business_date': '2026-01-01', 'store': 'DEMO-A', 'bill_no': 'B1', 'mop': 'PAYTM EDC', 'amount': 500.0}
        pool = pd.DataFrame([{'gateway': 'paytm', 'txn_ref': 'T1', 'business_date': '2026-01-01', 'store': 'DEMO-A',
                              'amount': 500.0, 'status': 'SUCCESS', 'txn_type': 'ACQUIRING', 'payment_mode': 'UPI'}])
        v = mm.validate_by_id(s, bill, 'T1', gateway_pool=pool)
        mm.record(s, bill, v.gateway, 'T1', 'manual_match_by_bill', 'Aditi', v)
        assert version.current(s) != before


def test_a_refund_changes_the_version(setup):
    c, f = setup
    version = c.app.state.data_version
    with f() as s:
        before = version.current(s)
        s.add(TransactionRefund(gateway='paytm', transaction_ref='T9', business_date='2026-01-01', store='DEMO-A', amount=10.0,
                                zoho_no='Z1', customer_name='Fictional', refund_date='2026-01-02', refund_status='released',
                                uploaded_by='test', uploaded_at=datetime(2026, 1, 2)))
        s.commit()
        assert version.current(s) != before


def test_a_new_completed_run_changes_the_version_and_drops_old_entries(setup, monkeypatch):
    c, f = setup
    login(c)
    version = c.app.state.data_version
    calls = _counting(monkeypatch, store_task_summary, 'summary_frame')
    with f() as s:
        before = version.current(s)
    c.get('/api/mop/summary/task-stores')
    c.get('/api/mop/summary/task-stores')
    assert len(calls) == 1
    with f() as s:
        s.add(Run(id=2, started_at=datetime(2026, 1, 2), finished_at=datetime(2026, 1, 2),
                  business_dates=json.dumps(['2026-01-01']), status='completed'))
        s.commit()
        assert version.current(s) != before
    c.get('/api/mop/summary/task-stores?run_id=1')                   # the same filters, but the old entry must not be served
    assert len(calls) == 2


def test_a_run_still_in_progress_does_not_change_the_version(setup):
    c, f = setup
    version = c.app.state.data_version
    with f() as s:
        before = version.current(s)
        s.add(Run(id=2, started_at=datetime(2026, 1, 2), business_dates='[]', status='running'))
        s.commit()
        assert version.current(s) == before


def test_cache_is_scoped_per_filter_and_per_day(setup, monkeypatch):
    c, _ = setup
    login(c)
    calls = _counting(monkeypatch, store_task_summary, 'summary_frame')
    c.get('/api/mop/summary/task-stores?store=DEMO-A')
    c.get('/api/mop/summary/task-stores?store=DEMO-B')               # another store is another key
    assert len(calls) == 2
    c.get('/api/mop/summary/task-stores?store=DEMO-A')
    c.get('/api/mop/summary/task-stores?store=DEMO-B')
    assert len(calls) == 2
    # the query string is part of the key whatever its order
    k1 = api_v2_cache.cache_key(_FakeRequest([('b', '2'), ('a', '1')]), 'r')
    k2 = api_v2_cache.cache_key(_FakeRequest([('a', '1'), ('b', '2')]), 'r')
    assert k1 == k2
    assert api_v2_cache.cache_key(_FakeRequest([('a', '1')]), 'r', day='2026-01-01') != api_v2_cache.cache_key(_FakeRequest([('a', '1')]), 'r', day='2026-01-02')
    # a new calendar day is a new key (task Age / Overdue change at midnight)
    monkeypatch.setattr(api_v2_cache, '_today', lambda: '2099-12-31')
    c.get('/api/mop/summary/task-stores?store=DEMO-A')
    assert len(calls) == 3


class _FakeRequest:
    def __init__(self, items):
        self.query_params = type('Q', (), {'multi_items': lambda self_: list(items)})()


def test_data_version_route_needs_a_sign_in_and_returns_the_hash(setup):
    c, f = setup
    assert c.get('/api/mop/data-version').status_code == 401
    login(c)
    r = c.get('/api/mop/data-version')
    assert r.status_code == 200
    body = r.json()
    with f() as s:
        assert body == {'run_id': 1, 'version': c.app.state.data_version.current(s)}
    assert r.headers['cache-control'] == 'no-store'


def test_data_version_route_reports_no_run_as_null(setup):
    c, f = setup
    login(c)
    with f() as s:
        s.query(Run).delete()
        s.commit()
    assert c.get('/api/mop/data-version').json()['run_id'] is None


WRAPPED_READS = ['/summary', '/cash', '/tasks', '/exceptions', '/summary/tables', '/summary/controls', '/summary/by-date',
                 '/summary/by-date/2026-01-01', '/summary/matched', '/summary/task-types', '/summary/task-types/high_float',
                 '/summary/task-stores', '/float', '/float/data-quality', '/drill/p/unmapped-txns']


@pytest.mark.parametrize('path', WRAPPED_READS)
def test_a_cache_hit_is_byte_identical_to_the_miss_and_the_route_is_wrapped(setup, path):
    c, _ = setup
    login(c)
    cache = c.app.state.response_cache
    assert len(cache) == 0
    miss = c.get('/api/mop' + path)
    assert miss.status_code == 200, miss.text
    assert len(cache) == 1                                           # the miss stored exactly one entry: the route is wrapped
    hit = c.get('/api/mop' + path)
    assert hit.status_code == 200
    assert hit.content == miss.content                               # byte for byte
    assert hit.headers['cache-control'] == 'no-store'
    assert len(cache) == 1


def test_an_error_response_is_never_cached(setup):
    c, _ = setup
    login(c)
    cache = c.app.state.response_cache
    assert c.get('/api/mop/summary/task-types/not-a-type').status_code == 404
    assert len(cache) == 0
    assert c.get('/api/mop/summary/task-types/not-a-type').status_code == 404
