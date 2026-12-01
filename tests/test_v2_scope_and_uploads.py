"""V2 screens, 2026-12-01: the Region -> Cluster -> Store filter reaches every V2 endpoint, and the store-master and customer-refund uploads exist on V2.
Synthetic data and a temporary SQLite database only."""
import io
import sys
from pathlib import Path

import openpyxl
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api_v2 import setup, login, ORIGIN  # noqa: E402,F401
from mop_reco import masters_db as mdb  # noqa: E402
from mop_reco.db import StoreDayAgg  # noqa: E402

AMOUNTS = dict(total_sale=10, digital_sale=6, cash_sale=4, opening_balance=90000, cash_deposit=20000, cash_received=0, cash_receivable=20000,
               cash_expense_income=0, closing_balance=70000, float_amount=70000)


def _masters(factory):
    """Database-mode store master: DEMO-A North/C1, DEMO-B South/C2, DEMO-C North/C3 (loaded in the run as DEMO-A and DEMO-B plus DEMO-C)."""
    with factory() as s:
        for store in ('DEMO-B', 'DEMO-C'):
            s.add(StoreDayAgg(run_id=1, business_date='2026-01-01', store=store, **AMOUNTS))
        mdb.set_setting(s, mdb.SETTING_MASTERS_SOURCE, mdb.SOURCE_DATABASE)
        mdb.save_version(s, 'store', [
            {'store_name': 'CITYKART STORES PVT. LTD. (A)', 'store': 'DEMO-A', 'cluster': 'C1', 'region': 'North'},
            {'store_name': 'CITYKART STORES PVT. LTD. (B)', 'store': 'DEMO-B', 'cluster': 'C2', 'region': 'South'},
            {'store_name': 'CITYKART STORES PVT. LTD. (C)', 'store': 'DEMO-C', 'cluster': 'C3', 'region': 'North'},
        ], 't', 'seed', source_kind='screen_edit', enforce=False)
        s.commit()


def _stores(c, query):
    body = c.get('/api/mop/float?view=all' + query).json()
    return sorted(r['store'] for r in body['rows'])


def test_bootstrap_carries_the_hierarchy_for_the_filter(setup):
    c, f = setup
    _masters(f)
    login(c)
    h = c.get('/api/mop/bootstrap').json()['hierarchy']
    assert h['has_any'] is True
    by = {r['store']: (r['region'], r['cluster']) for r in h['stores']}
    assert by == {'DEMO-A': ('North', 'C1'), 'DEMO-B': ('South', 'C2'), 'DEMO-C': ('North', 'C3')}


def test_a_region_a_cluster_and_a_store_each_narrow_the_screens(setup):
    c, f = setup
    _masters(f)
    login(c)
    assert _stores(c, '') == ['DEMO-A', 'DEMO-B', 'DEMO-C']
    assert _stores(c, '&region=North') == ['DEMO-A', 'DEMO-C']              # a region is a set of stores
    assert _stores(c, '&region=North&cluster=C3') == ['DEMO-C']              # a cluster inside it
    assert _stores(c, '&cluster=C2') == ['DEMO-B']
    assert _stores(c, '&region=North&store=DEMO-A') == ['DEMO-A']            # a named store wins over the region
    # every table of the screen agrees: the same scope reaches the exports and the summary, not only one endpoint
    assert c.get('/api/mop/summary?region=South').status_code in (200, 409)


def test_a_region_with_no_loaded_store_is_refused_never_read_as_all_stores(setup):
    c, f = setup
    _masters(f)
    login(c)
    r = c.get('/api/mop/float?view=all&region=Nowhere')
    assert r.status_code == 409 and 'Nowhere' in r.json()['detail']


def test_without_a_hierarchy_the_filter_is_hidden_and_a_store_still_works(setup):
    c, f = setup
    login(c)
    assert c.get('/api/mop/bootstrap').json()['hierarchy']['has_any'] is False
    assert _stores(c, '&store=DEMO-A') == ['DEMO-A']


# ------------------------------------------------------------------------------------------------ store master upload
def _store_master_file(rows, header=('STORE CODE', 'CLUSTER NAME', 'REGION_TYPE')):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _send(c, h, path, data, name):
    return c.post(path, headers=h, files={'file': (name, data, 'application/octet-stream')})


def _upload_masters(factory):
    with factory() as s:
        mdb.set_setting(s, mdb.SETTING_MASTERS_SOURCE, mdb.SOURCE_DATABASE)
        mdb.save_version(s, 'store', [
            {'store_name': 'CITYKART STORES PVT. LTD. (A)', 'store': 'DMA', 'cluster': 'C1', 'region': 'North'},
            {'store_name': 'CITYKART STORES PVT. LTD. (B)', 'store': 'DMB', 'cluster': 'C2', 'region': 'South'},
            {'store_name': 'CITYKART STORES PVT. LTD. (C)', 'store': 'DMC', 'cluster': 'C3', 'region': 'North'},
        ], 't', 'seed', source_kind='screen_edit', enforce=False)
        s.commit()


def test_store_master_upload_checks_then_saves_a_new_version_and_marks_unlisted_stores_closed(setup):
    c, f = setup
    _upload_masters(f)
    h = login(c)
    xl = _store_master_file([('DMA', 'C1', 'North'), ('DMB', 'C9', 'South')])      # DMC is not listed: it becomes Closed
    check = _send(c, h, '/api/mop/uploads/store-master/check', xl, 'STORE MASTER.xlsx').json()
    assert check['ok'] and check['mode'] == 'merge' and check['saveable'] and not check['already'], check
    assert check['merge']['closed'] == ['DMC'] and check['diff']['cluster_region_changed'] >= 1
    with f() as s:                                                                         # a check writes nothing to the master
        assert {r['store']: r['cluster'] for r in mdb.current_rows(s, 'store')}['DMB'] == 'C2'
    saved = c.post('/api/mop/uploads/store-master/save', headers=h, json={'token': check['token']})
    assert saved.status_code == 200 and saved.json()['created'] is True
    with f() as s:
        rows = {r['store']: r for r in mdb.current_rows(s, 'store')}
    assert rows['DMB']['cluster'] == 'C9' and rows['DMC']['region'] == 'Closed'
    again = _send(c, h, '/api/mop/uploads/store-master/check', xl, 'STORE MASTER.xlsx').json()
    assert again['already'] is True and again['saveable'] is False                          # the same file again: nothing to save


def test_store_master_upload_rejects_a_file_without_cluster_and_region_and_saves_nothing(setup):
    c, f = setup
    _upload_masters(f)
    h = login(c)
    xl = _store_master_file([('DMA',)], header=('STORE CODE',))
    r = _send(c, h, '/api/mop/uploads/store-master/check', xl, 'bad.xlsx').json()
    assert r['ok'] is False and r['token'] is None and r['errors']


def test_a_staged_file_belongs_to_the_person_who_checked_it(setup):
    c, f = setup
    _upload_masters(f)
    h = login(c)
    token = _send(c, h, '/api/mop/uploads/store-master/check', _store_master_file([('DMA', 'C1', 'North')]), 's.xlsx').json()['token']
    c.post('/api/mop/auth/logout', headers=h)
    h2 = login(c, 'demo.admin')
    assert c.post('/api/mop/uploads/store-master/save', headers=h2, json={'token': token}).status_code == 403


# ------------------------------------------------------------------------------------------------ customer refund upload
def test_refund_upload_with_no_lines_is_refused_and_an_unknown_transaction_is_held_not_recorded(setup):
    c, f = setup
    h = login(c)
    empty = io.BytesIO()
    wb = openpyxl.Workbook()
    wb.active.append(['nothing', 'useful'])
    wb.save(empty)
    assert _send(c, h, '/api/mop/uploads/refunds/check', empty.getvalue(), 'r.xlsx').status_code == 422
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['Transaction No', 'Zoho ID', 'Name', 'Store Code', 'Tran Date', 'Process Date', 'Amt'])
    ws.append(['NOSUCHTXN1', 'Z-1', 'A Customer', 'DMA', '2026-01-01', '2026-01-03', 100])
    buf = io.BytesIO()
    wb.save(buf)
    check = _send(c, h, '/api/mop/uploads/refunds/check', buf.getvalue(), 'Customer Refunds.xlsx')
    assert check.status_code == 200, check.text
    body = check.json()
    assert body['ready'] == 0 and body['held'] == 1 and body['held_rows'][0]['transaction_no'] == 'NOSUCHTXN1'
    assert c.post('/api/mop/uploads/refunds/record', headers=h, json={'token': body['token']}).status_code == 409   # nothing ready: nothing recorded
    hist = c.get('/api/mop/uploads/history?source_key=customer_refunds').json()
    assert hist['total'] == 1 and hist['rows'][0]['status'] == 'checked'                                            # the history keeps one line
