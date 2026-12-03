"""The gateway MDR totals computed once per run (gateway_day_agg, 2026-12-03): the stored totals must give the V2 MDR drill-down exactly what the
live path (grouping the gateway files) gives - same frame, same notes, same JSON. Synthetic data in a temporary warehouse and database only."""
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api_v2 import setup, login  # noqa: E402,F401
from mop_reco import gateway_agg, store_scope  # noqa: E402
from mop_reco import store_sheet_source as source  # noqa: E402
from mop_reco.db import GatewayDayAgg, R1BillLine  # noqa: E402
from mop_reco.gateway_frame import gateway_frame  # noqa: E402

DATES = ['2026-01-01', '2026-01-10', '2026-01-20', '2026-01-31', '2026-02-01', '2026-02-02']      # two months, so a month boundary and a sub-period both mean something
FULL = (date(2026, 1, 1), date(2026, 2, 2))
JANUARY = (date(2026, 1, 1), date(2026, 1, 31))
FEBRUARY = (date(2026, 2, 1), date(2026, 2, 2))


@pytest.fixture
def world(setup, tmp_path, monkeypatch):
    c, f = setup
    wh = tmp_path / 'warehouse'
    for name in ('paytm_settlement', 'axis_edc', 'bajaj'):
        (wh / name).mkdir(parents=True)
    monkeypatch.setattr(source, 'WAREHOUSE', wh)
    from api_v2_drill import _cache
    _cache.items.clear()
    for k, d in enumerate(DATES):
        x = 1 + k / 7                                                                  # awkward fractions, so float sums are not accidentally exact
        pd.DataFrame({
            'transaction_id': [f'P{k}{i}' for i in range(8)], 'business_date': d,
            'store': ['DEMO-A', 'DEMO-A', 'DEMO-B', 'DEMO-A', 'DEMO-A', None, 'DEMO-B', ''],
            'status': ['SUCCESS', 'SUCCESS', 'SUCCESS', 'FAILED', 'SUCCESS', 'SUCCESS', 'SUCCESS', 'SUCCESS'],
            'transaction_type': ['ACQUIRING'] * 6 + ['REFUND', 'ACQUIRING'],
            'payment_mode': ['UPI', 'CREDIT_CARD', 'DEBIT_CARD', 'UPI', 'WALLET', 'UPI', 'UPI', 'DEBIT_CARD'],
            'amount': [1000.37 * x, 2000.11 * x, 3000.53 * x, 9999.0, 50.07 * x, 700.19 * x, 12.0, 80.31 * x],
            'commission': [0.37 * x, 14.13 * x, 21.07 * x, 99.0, 1.01 * x, 5.17 * x, 0.0, 0.61 * x],
            'gst': [0.07 * x, 2.52 * x, 3.78 * x, 9.0, 0.1 * x, 0.93 * x, 0.0, 0.11 * x],
            'settled_amount': [999.93 * x, 1983.46 * x, 2975.68 * x, 0.0, 48.96 * x, 694.09 * x, 0.0, 79.59 * x]}
        ).to_parquet(wh / 'paytm_settlement' / f'{d}.parquet')
        pd.DataFrame({'RRN': [f'A{k}1', f'A{k}2'], 'business_date': d, 'store': ['DEMO-A', None], 'GROSS_AMT': [500.33 * x, 61.77 * x],
                      'MDR': [3.51 * x, 0.43 * x], 'GST': [0.63 * x, 0.07 * x], 'NET_AMT': [496.19 * x, 61.27 * x]}).to_parquet(wh / 'axis_edc' / f'{d}.parquet')
        pd.DataFrame({'Transaction Id': [f'J{k}1', f'J{k}2', f'J{k}3', f'J{k}4'], 'business_date': d, 'store': ['DEMO-A', 'DEMO-A', 'DEMO-B', 'DEMO-B'],
                      'Transaction Amount': [400.13 * x, 600.29 * x, 150.41 * x, 99.0], 'Transaction Status': ['Success', 'SUCCESS', 'SUCCESS', 'FAILED'],
                      'Total MDR': [2.03 * x, 3.01 * x, 0.77 * x, 0.0], 'Net Amount': [398.1 * x, 597.28 * x, 149.64 * x, 0.0]}).to_parquet(wh / 'bajaj' / f'{d}.parquet')
    with f() as s:
        for k, d in enumerate(DATES):
            s.add(R1BillLine(run_id=1, business_date=d, store='DEMO-A', bill_no=f'BJ{k}1', line_seq=1, mop='Bajajpay Card', mop_class='digital', amount=400.0,
                             matched=True, status='matched', matched_gateway='bajaj', matched_txn_ref=f'J{k}1'))
            s.add(R1BillLine(run_id=1, business_date=d, store='DEMO-B', bill_no=f'BJ{k}3', line_seq=1, mop='Bajajpay UPI', mop_class='digital', amount=150.0,
                             matched=True, status='matched', matched_gateway='bajaj', matched_txn_ref=f'J{k}3'))      # J{k}2 has no bill: 'unclassified'
        s.commit()
    return c, f, login(c)


def _live(s, period, scope):
    """What api_v2_drill.aggregated + the store mask give today."""
    frame, notes = gateway_frame(s, 1, period[0], period[1], False)
    small = frame.groupby(['store', 'channel', 'mode', 'gateway'], as_index=False).agg(
        transactions=('gross', 'size'), gross=('gross', 'sum'), mdr=('mdr', 'sum'), gst=('gst', 'sum'), net=('net', 'sum'))
    if scope:
        small = small[store_scope.mask(small['store'], scope)]
    return small.reset_index(drop=True), notes


def test_persisted_small_frame_equals_the_live_one_for_every_period_and_scope(world):
    c, f, h = world
    with f() as s:
        gateway_agg.persist(s, 1, *FULL)
        for period in (FULL, JANUARY, FEBRUARY, (date(2026, 1, 31), date(2026, 2, 1)), (date(2026, 1, 15), date(2026, 2, 1)), (date(2026, 1, 10), date(2026, 1, 20))):
            for scope in (None, 'DEMO-A', ('DEMO-A', 'DEMO-B'), '(unmapped)'):
                live_small, live_notes = _live(s, period, scope)
                small, notes = gateway_agg.small_frame(s, 1, period[0], period[1], scope)
                assert list(small.columns) == list(live_small.columns), (period, scope)
                assert_frame_equal(small, live_small, check_exact=False, rtol=1e-12, obj=f'{period} {scope}')
                assert notes == live_notes, (period, scope)


def test_the_stored_totals_keep_the_rows_the_notes_are_built_from(world):
    c, f, h = world
    with f() as s:
        gateway_agg.persist(s, 1, *FULL)
        rows = s.query(GatewayDayAgg).filter(GatewayDayAgg.run_id == 1).all()
        assert {(r.gateway, r.mode) for r in rows} >= {('paytm', 'other'), ('bajaj', 'unclassified'), ('bajaj', 'card'), ('bajaj', 'upi'), ('axis', 'card')}
        assert any(r.store == '(unmapped)' for r in rows)                                # a null or blank store is labelled, as the live path labels it
        _, notes = gateway_agg.small_frame(s, 1, *FULL, None)
        assert any('neither UPI nor card' in n for n in notes) and any('no matched bill' in n for n in notes)


def test_rows_are_written_once_per_run_and_replaced_on_a_second_persist(world):
    c, f, h = world
    with f() as s:
        first = gateway_agg.persist(s, 1, *FULL)
        assert first > 0 and s.query(GatewayDayAgg).filter(GatewayDayAgg.run_id == 1).count() == first
        assert gateway_agg.persist(s, 1, *FULL) == first                                 # replaced, never appended
        assert s.query(GatewayDayAgg).filter(GatewayDayAgg.run_id == 1).count() == first
        # a persist over a narrower range replaces the run's rows with that range's rows
        narrow = gateway_agg.persist(s, 1, *JANUARY)
        assert 0 < narrow < first and s.query(GatewayDayAgg).filter(GatewayDayAgg.run_id == 1).count() == narrow
        assert gateway_agg.small_frame(s, 1, *JANUARY, None) is not None
        assert gateway_agg.small_frame(s, 1, *FEBRUARY, None) is None                    # outside what the second persist covered: the live path answers


def test_an_older_run_with_no_rows_returns_none(world):
    c, f, h = world
    with f() as s:
        assert gateway_agg.small_frame(s, 1, *FULL, None) is None
        gateway_agg.persist(s, 1, *FULL)
        assert gateway_agg.small_frame(s, 1, *FULL, None) is not None
        assert gateway_agg.small_frame(s, 2, *FULL, None) is None                        # another run has none


def test_the_route_gives_the_same_json_before_and_after_the_table_exists(world):
    c, f, h = world
    queries = [f'mode={m}&date_from=2026-01-01&date_to=2026-02-02{extra}' for m in ('digital', 'card', 'upi')
               for extra in ('', '&store=DEMO-A', '&store=DEMO-B,DEMO-A')]
    queries += [f'mode={m}&date_from=2026-01-01&date_to=2026-01-31' for m in ('digital', 'card', 'upi')]

    def read_all():
        c.app.state.response_cache.clear()
        from api_v2_drill import _cache
        _cache.items.clear()
        out = []
        for q in queries:
            r = c.get(f'/api/mop/drill/mdr?{q}')
            assert r.status_code == 200, (q, r.text)
            out.append(r.content)
        return out

    with f() as s:
        assert s.query(GatewayDayAgg).count() == 0
    before = read_all()
    with f() as s:
        gateway_agg.persist(s, 1, *FULL)
        assert s.query(GatewayDayAgg).count() > 0
    after = read_all()
    assert len(before) == len(after) == len(queries)
    for q, b, a in zip(queries, before, after):
        assert a == b, q
    assert any(b'"rows":[{' in b for b in before)                                         # the comparison was not between two empty answers


def _write_outside_partition(wh, d):
    """Gateway rows dated outside the run (the 1 October rows a September file leaves behind, CLAUDE.md 6.25)."""
    pd.DataFrame({'transaction_id': ['PX1', 'PX2'], 'business_date': d, 'store': ['DEMO-A', 'DEMO-B'], 'status': 'SUCCESS', 'transaction_type': 'ACQUIRING',
                  'payment_mode': ['UPI', 'CREDIT_CARD'], 'amount': [111.11, 222.22], 'commission': [1.11, 2.22], 'gst': [0.2, 0.4], 'settled_amount': [109.8, 219.6]}
                 ).to_parquet(wh / 'paytm_settlement' / f'{d}.parquet')


def test_a_period_reaching_past_the_persisted_range_falls_back_to_the_live_path(world):
    c, f, h = world
    _write_outside_partition(source.WAREHOUSE, '2026-03-05')
    wide = 'mode=digital&date_from=2026-01-01&date_to=2026-03-31'
    inside = 'mode=digital&date_from=2026-01-01&date_to=2026-02-02'

    def read(q):
        c.app.state.response_cache.clear()
        from api_v2_drill import _cache
        _cache.items.clear()
        r = c.get(f'/api/mop/drill/mdr?{q}')
        assert r.status_code == 200, r.text
        return r.content

    live_wide, live_inside = read(wide), read(inside)
    assert live_wide != live_inside                                                   # the outside partition really changes the figures
    with f() as s:
        gateway_agg.persist(s, 1, *FULL)
        assert gateway_agg.small_frame(s, 1, date(2026, 1, 1), date(2026, 3, 31), None) is None            # reaches past the stored range
        assert gateway_agg.small_frame(s, 1, date(2025, 12, 1), date(2026, 2, 2), None) is None            # reaches before it
        assert gateway_agg.small_frame(s, 1, *FULL, None) is not None                                      # inside: the stored path is used
    assert read(wide) == live_wide                                                    # fell back: the outside rows are still counted
    assert read(inside) == live_inside


def test_gateway_frame_include_other_keeps_the_other_rows_and_the_default_does_not(world):
    c, f, h = world
    with f() as s:
        plain, notes_plain = gateway_frame(s, 1, *FULL, False)
        kept, notes_kept = gateway_frame(s, 1, *FULL, False, include_other=True)
        assert 'other' not in set(plain['mode'])
        other = kept[kept['mode'] == 'other']
        assert len(other) == len(DATES) and set(other['channel']) == {'Paytm other'}
        assert len(kept) == len(plain) + len(other)
        assert notes_plain == notes_kept
        assert_frame_equal(kept[kept['mode'] != 'other'].reset_index(drop=True), plain)
        only_a, _ = gateway_frame(s, 1, *FULL, False, store='DEMO-A')
        assert set(only_a['store']) == {'DEMO-A'} and len(only_a) == int((plain['store'] == 'DEMO-A').sum())


# ---------------------------------------------------------------------------------------------------------------------- Task 4b: one store, newest first
import api_v2_drill  # noqa: E402
from mop_reco import gateway_frame as gf  # noqa: E402

PADDED_DATE = '2026-01-15'


@pytest.fixture
def padded(world):
    """The world plus one more day whose stores are padded with whitespace, blank or whitespace-only: the arrow filter must label them exactly as `_store` does."""
    c, f, h = world
    wh = source.WAREHOUSE
    pd.DataFrame({'transaction_id': [f'PP{i}' for i in range(6)], 'business_date': PADDED_DATE,
                  'store': [' DEMO-A ', 'DEMO-A', '   ', '\t', None, 'DEMO-B  '], 'status': 'SUCCESS', 'transaction_type': 'ACQUIRING',
                  'payment_mode': ['UPI', 'DEBIT_CARD', 'UPI', 'CREDIT_CARD', 'UPI', 'UPI'], 'amount': [10.5, 20.25, 30.75, 40.5, 50.25, 60.125],
                  'commission': [0.1, 0.2, 0.3, 0.4, 0.5, 0.6], 'gst': [0.01, 0.02, 0.03, 0.04, 0.05, 0.06], 'settled_amount': [10.39, 20.03, 30.42, 40.06, 49.7, 59.5]}
                 ).to_parquet(wh / 'paytm_settlement' / f'{PADDED_DATE}.parquet')
    pd.DataFrame({'RRN': ['AP1', 'AP2'], 'business_date': PADDED_DATE, 'store': ['  ', ' DEMO-B'], 'GROSS_AMT': [5.5, 6.5], 'MDR': [0.05, 0.06], 'GST': [0.01, 0.01],
                  'NET_AMT': [5.4, 6.4]}).to_parquet(wh / 'axis_edc' / f'{PADDED_DATE}.parquet')
    return c, f, h


def _same(a, b, msg):
    if len(a) == 0 or len(b) == 0:
        assert len(a) == len(b) == 0, msg
        return
    assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True), obj=msg)


def test_arrow_store_filter_gives_the_same_frame_as_the_post_filter(padded):
    c, f, h = padded
    with f() as s:
        for with_ids in (True, False):
            for include_other in (False, True):
                full, _ = gateway_frame(s, 1, *FULL, with_ids, include_other=include_other)
                stores = set(full['store']) | {'NO-SUCH-STORE'}
                assert {'DEMO-A', 'DEMO-B', gf.UNMAPPED} <= stores
                for st in stores:
                    narrowed, notes = gateway_frame(s, 1, *FULL, with_ids, store=st, include_other=include_other)
                    _same(narrowed, full[full['store'] == st], f'{st} ids={with_ids} other={include_other}')
        # the notes of a store-scoped call describe that store's own rows; without a store they are the whole period's, as before
        _, notes_a = gateway_frame(s, 1, *FULL, False, store='DEMO-A')
        everything, _ = gateway_frame(s, 1, *FULL, False, include_other=True)
        n_other = int(((everything['store'] == 'DEMO-A') & (everything['mode'] == 'other')).sum())
        assert any(f'{n_other:,} Paytm transaction(s)' in n for n in notes_a) == (n_other > 0)
        _, whole_notes = gateway_frame(s, 1, *FULL, False)
        _, none_notes = gateway_frame(s, 1, *FULL, False, store=None)
        assert none_notes == whole_notes


def test_arrow_store_filter_reads_only_that_stores_rows(padded, monkeypatch):
    """The filter must happen before pandas builds its frames (that is the whole point): no frame handed to concat may hold another store's rows."""
    c, f, h = padded
    seen = []
    real = pd.concat

    def spy(objs, *a, **k):
        objs = list(objs)
        seen.extend(len(o) for o in objs)
        return real(objs, *a, **k)
    monkeypatch.setattr(pd, 'concat', spy)
    with f() as s:
        gateway_frame(s, 1, *FULL, True, store='DEMO-B')
    assert seen and max(seen) <= 7         # the post-filter read concatenates all 7 dates of 6-8 Paytm rows (36+ rows); the arrow filter keeps DEMO-B's few rows only


def test_transactions_page_equals_the_head_of_the_full_sort(padded):
    c, f, h = padded
    with f() as s:
        for store in ('DEMO-A', 'DEMO-B', gf.UNMAPPED):
            for mode in ('digital', 'upi', 'card'):
                full, _ = gateway_frame(s, 1, *FULL, True)
                full = gf._mode_filter(full[full['store'] == store], mode).sort_values(['business_date', 'gateway', 'txn_id'], ascending=[False, True, True])
                n = len(full)
                assert n > 4
                per_day = full.groupby('business_date', sort=False).size().tolist()
                cut_mid = per_day[0] + 1                           # lands inside the second date: that date must be complete before the cut
                for limit in (1, 3, cut_mid, n - 1, n, n + 50):
                    page = gf.transactions_page(s, 1, FULL[0], FULL[1], store, mode, limit)
                    _same(page, full.head(limit), f'{store} {mode} {limit}')
        # the period is honoured: January only
        full, _ = gateway_frame(s, 1, *JANUARY, True)
        want = full[full['store'] == 'DEMO-A'].sort_values(['business_date', 'gateway', 'txn_id'], ascending=[False, True, True])
        _same(gf.transactions_page(s, 1, JANUARY[0], JANUARY[1], 'DEMO-A', 'digital', 10_000), want, 'january')
        assert gf.transactions_page(s, 1, date(2025, 1, 1), date(2025, 1, 5), 'DEMO-A', 'digital', 10).empty


def test_transactions_page_makes_one_store_scoped_pass(padded, monkeypatch):
    c, f, h = padded
    calls = []
    real = gf.gateway_frame

    def spy(session, run_id, lo, hi, with_ids, store=None, include_other=False):
        calls.append((lo, hi, with_ids, store))
        return real(session, run_id, lo, hi, with_ids, store=store, include_other=include_other)
    monkeypatch.setattr(gf, 'gateway_frame', spy)
    with f() as s:
        gf.transactions_page(s, 1, FULL[0], FULL[1], 'DEMO-A', 'digital', 3)
    assert calls == [(FULL[0], FULL[1], True, 'DEMO-A')]


def test_files_listing_picks_up_a_new_partition(world, monkeypatch):
    import os
    c, f, h = world
    wh = source.WAREHOUSE
    dates = {'2026-01-01', '2026-01-02', '2026-01-10'}
    scans = []
    real = os.scandir

    def spy(path):
        scans.append(str(path))
        return real(path)
    monkeypatch.setattr(gf.os, 'scandir', spy)
    first = gf._files('axis_edc', dates)
    assert [p.stem for p in first] == ['2026-01-01', '2026-01-10']
    n = len(scans)
    assert gf._files('axis_edc', dates) == first and len(scans) == n                 # the folder is listed once, not on every call
    (wh / 'axis_edc' / '_manifest.parquet').write_bytes(b'x')                        # a stem starting with _ is never a partition
    new = wh / 'axis_edc' / '2026-01-02.parquet'
    new.write_bytes((wh / 'axis_edc' / '2026-01-01.parquet').read_bytes())
    st = os.stat(wh / 'axis_edc')
    os.utime(wh / 'axis_edc', ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))   # a coarse clock must not hide the change
    again = gf._files('axis_edc', dates)
    assert [p.stem for p in again] == ['2026-01-01', '2026-01-02', '2026-01-10'] and len(scans) > n
    assert gf._files('no_such_folder', dates) == []


def test_threaded_read_keeps_partition_order(padded, monkeypatch):
    c, f, h = padded
    with f() as s:
        threaded = {}
        for key, kw in {'plain': {}, 'ids': {}, 'store': {'store': 'DEMO-A'}, 'unmapped': {'store': gf.UNMAPPED}}.items():
            threaded[key] = gateway_frame(s, 1, *FULL, True, **kw)
        assert len(gf._files('paytm_settlement', gf._dates(*FULL))) > 4               # the threaded branch really was the one used
        monkeypatch.setattr(gf, 'PARALLEL_MIN_FILES', 10_000)                         # the serial reference
        for key, kw in {'plain': {}, 'ids': {}, 'store': {'store': 'DEMO-A'}, 'unmapped': {'store': gf.UNMAPPED}}.items():
            serial = gateway_frame(s, 1, *FULL, True, **kw)
            assert_frame_equal(threaded[key][0], serial[0], obj=key)
            assert threaded[key][1] == serial[1]


ROUTE_QUERIES = [f'mode={m}&target_store={t}&date_from=2026-01-01&date_to=2026-02-02' for m in ('digital', 'card', 'upi') for t in ('DEMO-A', 'DEMO-B')]


def _read_route(c, queries):
    c.app.state.response_cache.clear()
    api_v2_drill._cache.items.clear()
    out = []
    for q in queries:
        r = c.get(f'/api/mop/drill/mdr/transactions?{q}')
        assert r.status_code == 200, (q, r.text)
        out.append(r.content)
    return out


def test_the_route_gives_the_same_json_with_and_without_stored_totals(padded, monkeypatch):
    c, f, h = padded
    with f() as s:
        assert s.query(GatewayDayAgg).count() == 0
    before = _read_route(c, ROUTE_QUERIES)                                           # the old path: the whole period's frame
    with f() as s:
        gateway_agg.persist(s, 1, *FULL)
    calls = []
    real = gf.gateway_frame

    def spy(session, run_id, lo, hi, with_ids, store=None, include_other=False):
        calls.append((lo, hi, with_ids, store))
        return real(session, run_id, lo, hi, with_ids, store=store, include_other=include_other)
    monkeypatch.setattr(gf, 'gateway_frame', spy)
    monkeypatch.setattr(api_v2_drill, 'gateway_frame', spy)
    after = _read_route(c, ROUTE_QUERIES)
    for q, b, a in zip(ROUTE_QUERIES, before, after):
        assert a == b, q
    assert any(b'"rows":[{' in b for b in before)
    assert calls and all(with_ids and st is not None for lo, hi, with_ids, st in calls)      # the whole period is read WITH a store (the arrow filter keeps it small), never every store


def test_a_period_outside_the_stored_range_still_gives_the_old_answer(padded):
    c, f, h = padded
    _write_outside_partition(source.WAREHOUSE, '2026-03-05')
    wide = ['mode=digital&target_store=DEMO-A&date_from=2026-01-01&date_to=2026-03-31', 'mode=upi&target_store=DEMO-B&date_from=2026-01-01&date_to=2026-03-31']
    old = _read_route(c, wide)
    assert b'PX1' in old[0]
    with f() as s:
        gateway_agg.persist(s, 1, *FULL)
    assert _read_route(c, wide) == old


def test_max_txn_rows_truncation_and_flag_are_preserved(padded, monkeypatch):
    c, f, h = padded
    monkeypatch.setattr(api_v2_drill, 'MAX_TXN_ROWS', 7)
    q = ['mode=digital&target_store=DEMO-A&date_from=2026-01-01&date_to=2026-02-02', 'mode=card&target_store=DEMO-B&date_from=2026-01-01&date_to=2026-02-02']
    old = _read_route(c, q)
    import json
    body = json.loads(old[0])
    assert body['truncated'] is True and len(body['rows']) == 7 and body['total'] > 7
    assert json.loads(old[1])['truncated'] is False
    with f() as s:
        gateway_agg.persist(s, 1, *FULL)
    assert _read_route(c, q) == old
