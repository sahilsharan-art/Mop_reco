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
from test_api_v2_workflows import workflow  # noqa: E402,F401
from test_v2_drill import world, D as DRILL_DAY  # noqa: E402,F401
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

def test_the_default_life_is_fifteen_minutes():
    assert ResponseCache().ttl == 900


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


class _SpyEvent(threading.Event):
    """The in-flight event with a hook: `waiting` is set the moment a second caller blocks on it (no sleeps needed to know it did)."""
    def __init__(self):
        super().__init__()
        self.waiting = threading.Event()

    def wait(self, timeout=None):
        self.waiting.set()
        return super().wait(timeout)


def _spy_on_flight(cache, key, version):
    flight = cache._flights[(key, version)]               # present while the leader is computing
    spy = _SpyEvent()
    flight.event = spy
    return spy


def test_two_concurrent_identical_requests_compute_once():
    cache = ResponseCache()
    started, release, second_entering = threading.Event(), threading.Event(), threading.Event()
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
    assert (('k',), 'v') in cache._flights                           # and its flight is registered
    spy = _spy_on_flight(cache, ('k',), 'v')

    def second_call():
        second_entering.set()
        results.append(cache.get_or_compute(('k',), 'v', compute))
    second = threading.Thread(target=second_call)
    second.start()
    assert second_entering.wait(10)
    assert spy.waiting.wait(10)                                      # the second caller is blocked ON THE FLIGHT, not computing
    assert len(calls) == 1 and results == []
    release.set()
    first.join(10)
    second.join(10)
    assert len(calls) == 1 and results == [{'answer': 42}, {'answer': 42}]
    assert cache._flights == {}                                      # the flight is cleaned up


def test_an_exception_in_compute_is_not_cached_and_waiting_callers_retry():
    cache = ResponseCache()
    started, release, second_entering = threading.Event(), threading.Event(), threading.Event()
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
        second_entering.set()
        outcome['waiter'] = cache.get_or_compute(('k',), 'v', waiter_compute)

    t1 = threading.Thread(target=leader)
    t1.start()
    assert started.wait(10)
    assert (('k',), 'v') in cache._flights
    spy = _spy_on_flight(cache, ('k',), 'v')
    t2 = threading.Thread(target=waiter)
    t2.start()
    assert second_entering.wait(10)
    assert spy.waiting.wait(10)                                      # blocked on the leader's flight
    assert attempts == ['leader'] and 'waiter' not in outcome
    release.set()
    t1.join(10)
    t2.join(10)
    assert outcome == {'leader': 'boom', 'waiter': 'recovered'}      # the error reached the leader only
    assert attempts == ['leader', 'waiter']
    assert cache.get_or_compute(('k',), 'v', lambda: 'never') == 'recovered'   # the success is stored, the failure never was
    assert cache._flights == {}


def test_the_oldest_entries_are_evicted_above_max_items():
    cache = ResponseCache(max_items=2)
    for i in range(3):
        cache.get_or_compute((i,), 'v', lambda i=i: i)
    assert len(cache) == 2
    calls = []
    cache.get_or_compute((0,), 'v', lambda: calls.append(1) or 0)
    assert calls == [1]                                              # key 0 was the oldest and is gone


# ------------------------------------------------------------------------------------------------ the version memo

def _memo_version(setup, memo_seconds=2.0):
    c, f = setup
    clock = FakeClock()
    calls = []

    def match_state(s):
        calls.append(1)
        return (0, 0, 0)
    return DataVersion(match_state, clock=clock, memo_seconds=memo_seconds), clock, calls, f


def test_two_version_reads_within_two_seconds_compute_once(setup):
    version, clock, calls, f = _memo_version(setup)
    with f() as s:
        first = version.current(s)
        clock.now += 1.9
        assert version.current(s) == first
    assert len(calls) == 1


def test_the_version_is_recomputed_once_the_memo_is_older_than_two_seconds(setup):
    version, clock, calls, f = _memo_version(setup)
    with f() as s:
        version.current(s)
        clock.now += 2.0
        version.current(s)
        version.current(s)
    assert len(calls) == 2


def test_a_change_outside_the_api_is_picked_up_within_two_seconds(setup):
    version, clock, calls, f = _memo_version(setup)
    with f() as s:
        before = version.current(s)
        s.add(Run(id=2, started_at=datetime(2026, 1, 2), finished_at=datetime(2026, 1, 2), business_dates='[]', status='completed'))
        s.commit()
        assert version.current(s) == before                    # still the memo
        clock.now += 2.1
        assert version.current(s) != before                    # a new completed run is seen after the memo lapses


def test_bump_clears_the_memo_so_the_next_read_sees_a_write(setup):
    version, clock, calls, f = _memo_version(setup)
    with f() as s:
        before = version.current(s)
        version.bump()
        after = version.current(s)
    assert after != before and len(calls) == 2                  # no clock advance: the bump alone forced the recompute


def test_a_bump_during_the_computation_is_not_stored_as_the_memo(setup):
    """STORE guard (`if self.epoch == epoch` before `self._memo = ...`): a value computed while a write landed may already be stale, so it must
    not be kept at all. The read guard cannot mask this test: it inspects the memo itself."""
    c, f = setup
    holder = {}

    def match_state(s):
        holder['v'].bump()                                      # a write lands while the version is being computed
        return (0, 0, 0)
    version = DataVersion(match_state, clock=FakeClock(), memo_seconds=2.0)
    holder['v'] = version
    with f() as s:
        version.current(s)
    assert version._memo is None                                # without the store guard this holds (now, 0, <stale version>)


def test_a_memo_from_an_older_epoch_is_never_served(setup):
    """READ guard (`memo[1] == epoch`): even a memo that is still inside its 2 s life is refused once the epoch has moved on. The epoch is moved
    directly (not through bump(), which would clear the memo) so only the read guard stands between the stale memo and the caller."""
    version, clock, calls, f = _memo_version(setup)
    with f() as s:
        old = version.current(s)
        version.epoch += 1                                      # no clock advance, memo untouched
        assert version._memo is not None and version._memo[2] == old
        assert version.current(s) != old
    assert len(calls) == 2


def test_memo_seconds_zero_never_memoises(setup):
    version, clock, calls, f = _memo_version(setup, memo_seconds=0)
    with f() as s:
        version.current(s)
        version.current(s)
    assert len(calls) == 2


def test_a_manual_match_recorded_through_the_api_is_visible_to_the_next_read(workflow):
    c, _ = workflow
    h = login(c)
    assert c.get('/api/mop/exceptions/bills').json()['total'] == 1
    data = dict(run_id=1, bill_no='SYN-BILL-1', transaction_ref='90000000000000000001', reason_code='operator_review', reason='Synthetic evidence', confirmed=True)
    assert c.post('/api/mop/matching/apply', headers=h, json=data).status_code == 200      # no clock advance: the bump clears the memo
    assert c.get('/api/mop/exceptions/bills').json()['total'] == 0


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


def _unmemoed(client):
    """A DataVersion over the app's own match_state with the 2 s memo off: these tests change the database directly, outside the API."""
    return DataVersion(client.app.state.data_version._match_state, memo_seconds=0)


def test_recording_a_manual_match_changes_the_version(setup):
    c, f = setup
    version = _unmemoed(c)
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
    version = _unmemoed(c)
    with f() as s:
        before = version.current(s)
        s.add(TransactionRefund(gateway='paytm', transaction_ref='T9', business_date='2026-01-01', store='DEMO-A', amount=10.0,
                                zoho_no='Z1', customer_name='Fictional', refund_date='2026-01-02', refund_status='released',
                                uploaded_by='test', uploaded_at=datetime(2026, 1, 2)))
        s.commit()
        assert version.current(s) != before


def test_a_new_completed_run_changes_the_version_and_drops_old_entries(setup, monkeypatch):
    """The SAME query string before and after (an explicit run_id=1, so the resolved run and so the key are unchanged): only the data version can
    stop the entry stored before the new run being served after it. The app's own (memoised) version is read through an injected clock."""
    c, f = setup
    login(c)
    clock = FakeClock()
    c.app.state.data_version._clock = clock
    calls = _counting(monkeypatch, store_task_summary, 'summary_frame')
    url = '/api/mop/summary/task-stores?run_id=1'
    c.get(url)
    c.get(url)
    assert len(calls) == 1                                           # stored, then served
    with f() as s:
        s.add(Run(id=2, started_at=datetime(2026, 1, 2), finished_at=datetime(2026, 1, 2),
                  business_dates=json.dumps(['2026-01-01']), status='completed'))
        s.commit()
    c.get(url)
    assert len(calls) == 1                                           # inside the 2 s memo the new run is not yet seen (the documented bound)
    clock.now += 3.0                                                 # past the memo
    c.get(url)
    assert len(calls) == 2                                           # the old entry is NOT served: the version moved with the new run
    c.get(url)
    assert len(calls) == 2


def test_a_run_still_in_progress_does_not_change_the_version(setup):
    c, f = setup
    version = _unmemoed(c)
    with f() as s:
        before = version.current(s)
        s.add(Run(id=2, started_at=datetime(2026, 1, 2), business_dates='[]', status='running'))
        s.commit()
        assert version.current(s) == before


def test_the_run_id_is_part_of_the_key():
    req = _FakeRequest([('a', '1')])
    assert api_v2_cache.cache_key(req, 'r', run_id=1) != api_v2_cache.cache_key(req, 'r', run_id=2)
    assert api_v2_cache.cache_key(req, 'r', run_id=1) == api_v2_cache.cache_key(req, 'r', run_id=1)


def test_two_different_runs_never_share_an_entry_even_when_the_version_is_equal(setup, monkeypatch):
    """A run can complete between `period` resolving the latest run and the version being read, storing the OLD run's figures under the
    NEW version. Pin the version to prove the key alone separates the runs."""
    c, f = setup
    login(c)
    monkeypatch.setattr(c.app.state.data_version, 'current', lambda session: 'pinned')
    calls = _counting(monkeypatch, store_task_summary, 'summary_frame')
    c.get('/api/mop/summary/task-stores')
    c.get('/api/mop/summary/task-stores')
    assert len(calls) == 1
    with f() as s:
        s.add(Run(id=2, started_at=datetime(2026, 1, 2), finished_at=datetime(2026, 1, 2),
                  business_dates=json.dumps(['2026-01-01']), status='completed'))
        s.commit()
    c.get('/api/mop/summary/task-stores')                            # resolves run 2 now: must not be served run 1's entry
    assert len(calls) == 2
    c.get('/api/mop/summary/task-stores?run_id=1')                   # an explicit run 1 is its own entry (its query string differs) ...
    c.get('/api/mop/summary/task-stores?run_id=1')
    assert len(calls) == 3                                           # ... computed once, then served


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


# ------------------------------------------------------------------------------------------------ the exceptions / matching / refunds / cms reads

MORE_WRAPPED_READS = ['/exceptions/bills', '/exceptions/transactions', '/exceptions/second-open', '/matching', '/matching?register=manual',
                      '/refunds', '/cms', '/parked', '/masters/store']


@pytest.mark.parametrize('path', MORE_WRAPPED_READS)
def test_the_other_screen_reads_are_cached_and_byte_identical(workflow, path):
    c, _ = workflow
    login(c)
    cache = c.app.state.response_cache
    assert len(cache) == 0
    miss = c.get('/api/mop' + path)
    assert miss.status_code == 200, miss.text
    assert len(cache) == 1                                           # stored exactly once: the route is wrapped
    hit = c.get('/api/mop' + path)
    assert hit.status_code == 200 and hit.content == miss.content
    assert hit.headers['cache-control'] == 'no-store'
    assert len(cache) == 1


def test_a_manual_match_through_the_api_is_seen_by_the_cached_matching_and_exception_reads(workflow):
    c, _ = workflow
    h = login(c)
    before = c.get('/api/mop/exceptions/bills').json()
    assert before['total'] == 1
    assert c.get('/api/mop/matching').json()['rows'][0]['effective_matched'] is False
    data = dict(run_id=1, bill_no='SYN-BILL-1', transaction_ref='90000000000000000001', reason_code='operator_review', reason='Synthetic evidence', confirmed=True)
    assert c.post('/api/mop/matching/apply', headers=h, json=data).status_code == 200
    assert c.get('/api/mop/matching').json()['rows'][0]['effective_matched'] is True
    assert c.get('/api/mop/exceptions/bills').json()['total'] == 0


def test_the_cluster_read_keys_on_its_run_id_query_value_and_never_caches_an_error(workflow):
    c, _ = workflow
    login(c)
    cache = c.app.state.response_cache
    assert c.get('/api/mop/exceptions/clusters/1?run_id=1').status_code == 404      # no such cluster: an error, not cached
    assert len(cache) == 0
    k1 = api_v2_cache.cache_key(_FakeRequest([('run_id', '1')]), 'exceptions/clusters/{cid}', cid=1)
    k2 = api_v2_cache.cache_key(_FakeRequest([('run_id', '2')]), 'exceptions/clusters/{cid}', cid=1)
    assert k1 != k2


# ------------------------------------------------------------------------------------------------ /notices and the drill reads

DRILL_READS = ['/notices', '/drill/sale/dates', f'/drill/sale/stores?business_date={DRILL_DAY}',
               f'/drill/sale/bills?business_date={DRILL_DAY}&target_store=DEMO-A', '/drill/mdr?mode=card', '/drill/mdr?mode=digital',
               '/drill/mdr/transactions?mode=card&target_store=DEMO-A']


@pytest.mark.parametrize('path', DRILL_READS)
def test_notices_and_the_drill_reads_are_cached_and_byte_identical(world, path):
    c, _, _ = world
    cache = c.app.state.response_cache
    assert len(cache) == 0
    miss = c.get('/api/mop' + path)
    assert miss.status_code == 200, miss.text
    assert len(cache) == 1                                           # stored exactly once: the route is wrapped
    hit = c.get('/api/mop' + path)
    assert hit.status_code == 200 and hit.content == miss.content
    assert hit.headers['cache-control'] == 'no-store'
    assert len(cache) == 1


@pytest.mark.parametrize('path,status', [('/drill/mdr/transactions?mode=bogus&target_store=DEMO-A', 422),
                                         ('/drill/mdr/transactions?mode=card&target_store=DEMO-A&store=DEMO-B', 409),
                                         ('/drill/mdr?mode=bogus', 422),
                                         (f'/drill/sale/bills?business_date=2025-05-05&target_store=DEMO-A', 409),
                                         (f'/drill/sale/bills?business_date={DRILL_DAY}&target_store=DEMO-A&store=DEMO-B', 409)])
def test_a_drill_error_is_never_cached(world, path, status):
    c, _, _ = world
    cache = c.app.state.response_cache
    assert c.get('/api/mop' + path).status_code == status
    assert len(cache) == 0
    assert c.get('/api/mop' + path).status_code == status
    assert len(cache) == 0


# ------------------------------------------------------------------------------------------------ /notices follows the version

def test_notices_reflect_a_change_in_the_source_folders_after_any_successful_write(setup, monkeypatch):
    """The month-readiness probe (what the source folders hold) has its own 120 s cache and /notices used to have a 60 s one: a write bumped the
    epoch, the outer cache missed, and the inner ones handed back the pre-change list to be stored for 15 minutes."""
    import api_v2_notices
    from datetime import date
    from mop_reco import run_coverage as rc
    c, f = setup
    h = login(c)
    api_v2_notices._readiness_cache.clear()                          # module-level and shared by every app a test builds (each starts at epoch 0)
    on_disk = {'files': {'pos_bill_wise': {date(2026, 2, 3)}}}
    probes = []

    def probe(config, a, b):
        probes.append(1)
        return rc.month_statuses({k: set(v) for k, v in on_disk['files'].items()}, a, b)
    monkeypatch.setattr(rc, 'readiness_for_run', probe)
    monkeypatch.setattr(rc, 'month_notices_enabled', lambda raw: True)   # the banner is off by default (2026-12-07); this test is about its cache

    def february():
        body = c.get('/api/mop/notices').json()
        return [n['text'] for n in body['notices'] if n['key'] == 'month_2026_02']

    before = february()
    assert before and february() == before and len(probes) == 1      # warm: probed once, then served
    on_disk['files']['paytm_settlement'] = {date(2026, 2, 3)}        # a file is dropped straight into a source folder
    assert february() == before                                      # no write yet: the cached list stands (the documented TTL bound)
    assert c.post('/api/mop/tasks/1', headers=h, json={'action': 'remark', 'text': 'Any successful write'}).status_code == 200
    after = february()
    assert after != before and len(probes) == 2                      # the next /notices re-probed the folders and shows the new file


def test_notices_carry_no_month_readiness_banner_by_default(setup, monkeypatch):
    """Operator, 2026-12-07: no "December is incomplete" banner, even when a month after the run holds some sources."""
    import api_v2_notices
    from datetime import date
    from mop_reco import run_coverage as rc
    c, f = setup
    login(c)
    api_v2_notices._readiness_cache.clear()
    monkeypatch.setattr(rc, 'readiness_for_run', lambda config, a, b: rc.month_statuses({'pos_bill_wise': {date(2026, 2, 3)}}, a, b))
    keys = [n['key'] for n in c.get('/api/mop/notices').json()['notices']]
    assert not [k for k in keys if k.startswith('month_')]
