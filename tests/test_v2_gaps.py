"""The three V2 gaps closed on 25 Nov 2026 (Float, Summary tables, Exceptions pairing) - synthetic data and a temporary SQLite database only."""
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api_v2 import setup, login, ORIGIN  # noqa: E402,F401
from mop_reco import manual_match as mm  # noqa: E402
from mop_reco.db import Exception_, ManualMatch, StoreDayAgg, StoreTask  # noqa: E402


def _high_float_store(factory, store='DEMO-B', opening=90000, deposit=20000):
    with factory() as s:
        s.add(StoreDayAgg(run_id=1, business_date='2026-01-01', store=store, total_sale=0, digital_sale=0, cash_sale=0, opening_balance=opening,
                          cash_deposit=deposit, cash_received=0, cash_receivable=deposit, cash_expense_income=0, closing_balance=opening - deposit,
                          float_amount=opening - deposit))
        s.commit()


# ------------------------------------------------------------------------------------------------ Float

def test_float_default_view_is_the_work_queue_with_tiles_and_quality(setup):
    c, f = setup
    _high_float_store(f)
    login(c)
    body = c.get('/api/mop/float').json()
    assert [r['store'] for r in body['rows']] == ['DEMO-B']                       # high float, no remark: the work queue (DEMO-A is at the threshold)
    assert body['tiles']['stores_above'] == 1 and body['tiles']['float_above'] == 70000.0 and body['tiles']['high_no_remark'] == 1
    assert body['quality']['negative_n'] == 0
    assert c.get('/api/mop/float?view=all').json()['total'] == 2


def test_a_float_remark_takes_a_store_day_out_of_the_work_queue_and_keeps_history(setup):
    c, f = setup
    _high_float_store(f)
    h = login(c)
    assert c.post('/api/mop/float/remark', headers=h, json={'store': 'DEMO-B', 'business_date': '2026-01-01', 'text': 'Pickup missed'}).status_code == 200
    assert c.get('/api/mop/float').json()['rows'] == []                            # remarked: no longer in the queue
    hist = c.get('/api/mop/float/history?store=DEMO-B&business_date=2026-01-01').json()
    assert len(hist) == 1 and hist[0]['remark'] == 'Pickup missed'
    shown = {r['store']: r for r in c.get('/api/mop/float?view=high').json()['rows']}
    assert shown['DEMO-B']['remark'] == 'Pickup missed' and shown['DEMO-B']['remark_by'] == 'Fictional Operator'


def test_negative_float_is_listed_never_floored(setup):
    c, f = setup
    _high_float_store(f, 'DEMO-C', opening=5000, deposit=20000)                    # a deposit larger than the opening
    login(c)
    body = c.get('/api/mop/float?view=all').json()
    assert body['quality']['negative_n'] == 1 and body['quality']['negative_value'] == -15000.0
    neg = c.get('/api/mop/float/data-quality').json()['negative']
    assert neg[0]['store'] == 'DEMO-C' and neg[0]['float_amount'] == -15000.0


def test_float_upload_validates_every_row_and_applies_nothing_until_confirmed(setup):
    c, f = setup
    _high_float_store(f)
    h = login(c)
    sheet = pd.DataFrame([{'store': 'DEMO-B', 'business_date': '2026-01-01', 'remark': 'Agency delayed'},
                          {'store': 'DEMO-A', 'business_date': '2026-01-01', 'remark': 'not high float'},
                          {'store': 'NOPE', 'business_date': '2026-01-01', 'remark': 'unknown store'}])
    buf = io.BytesIO()
    sheet.to_excel(buf, index=False)
    files = {'file': ('f.xlsx', buf.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}
    preview = c.post('/api/mop/float/upload', headers=h, files=files).json()
    assert preview['accepted'] == 1 and preview['rejected'] == 2 and preview['applied'] == 0
    assert c.get('/api/mop/float').json()['total'] == 1                            # nothing applied yet
    done = c.post('/api/mop/float/upload?confirm=true', headers=h, files=files).json()
    assert done['applied'] == 1
    assert c.get('/api/mop/float').json()['total'] == 0


# ------------------------------------------------------------------------------------------------ Summary tables

def test_summary_by_date_carries_total_and_each_date_opens_onto_its_stores(setup):
    c, f = setup
    _high_float_store(f)
    login(c)
    body = c.get('/api/mop/summary/by-date').json()
    assert [r['date'] for r in body['rows']] == ['2026-01-01', 'TOTAL'] and body['date_check'] == []
    stores = c.get('/api/mop/summary/by-date/2026-01-01').json()['rows']
    assert [r['store'] for r in stores] == ['DEMO-A', 'DEMO-B']


def test_summary_tables_report_the_two_sided_controls(setup):
    c, _ = setup
    login(c)
    body = c.get('/api/mop/summary/tables').json()
    assert body['bills_ok'] is True and body['txns_ok'] is True
    assert set(body['bills']) == {'open', 'auto', 'manual', 'total'}
    assert 'unmapped_n' in body['txns']
    assert c.get('/api/mop/summary/controls').status_code == 200
    assert c.get('/api/mop/summary/matched').json()['total'] == 0


def test_the_new_summary_routes_need_sign_in(setup):
    c, _ = setup
    for path in ('/float', '/float/data-quality', '/summary/tables', '/summary/by-date', '/summary/matched', '/exceptions/bills', '/exceptions/transactions'):
        assert c.get('/api/mop' + path).status_code == 401, path


# ------------------------------------------------------------------------------------------------ Exceptions pairing

def _exc(factory, key, kind, store, amount, detail, date='2026-01-01', time=None):
    with factory() as s:
        s.add(Exception_(exception_key=key, reconciliation='R1', type=kind, business_date=date, store=store, amount=amount, detail=json.dumps(detail),
                         status='open', first_seen_run_id=1, last_seen_run_id=1, transaction_time=time))
        s.commit()


def _seed_pair(factory):
    _exc(factory, 'b1', 'bill_not_matched', 'DEMO-A', 500.0, {'bill_no': 'BILL-1', 'mop': 'PAYTM EDC'})
    _exc(factory, 'b2', 'bill_not_matched', 'DEMO-A', 777.0, {'bill_no': 'BILL-2', 'mop': 'PAYTM EDC'})
    _exc(factory, 't1', 'unmapped_gateway_transaction', 'DEMO-A', 500.0, {'gateway': 'paytm', 'transaction_id': 'TXN-AAA'}, time='10:00:00')


def test_exception_bills_carry_the_one_suggested_transaction_and_none_where_nothing_fits(setup):
    c, f = setup
    _seed_pair(f)
    login(c)
    body = c.get('/api/mop/exceptions/bills').json()
    rows = {r['bill_no']: r for r in body['rows']}
    assert rows['BILL-1']['Txn 1'] == 'TXN-AAA' and rows['BILL-1']['Amount 1'] == 500.0 and rows['BILL-1']['Txn 2'] == ''
    assert rows['BILL-2']['Txn 1'] == '' and rows['BILL-2']['Amount 1'] is None
    assert body['pairing']['exact'] == 1 and body['pairing']['none'] == 1
    txns = c.get('/api/mop/exceptions/transactions').json()['rows']
    assert [r['transaction_id'] for r in txns] == ['TXN-AAA'] and 'matched_bill' in txns[0]


def test_a_transaction_is_suggested_to_one_bill_only(setup):
    c, f = setup
    _exc(f, 'b1', 'bill_not_matched', 'DEMO-A', 500.0, {'bill_no': 'BILL-1', 'mop': 'PAYTM EDC'})
    _exc(f, 'b3', 'bill_not_matched', 'DEMO-A', 500.0, {'bill_no': 'BILL-3', 'mop': 'PAYTM EDC'})
    _exc(f, 't1', 'unmapped_gateway_transaction', 'DEMO-A', 500.0, {'gateway': 'paytm', 'transaction_id': 'TXN-AAA'}, time='10:00:00')
    login(c)
    suggested = [r['Txn 1'] for r in c.get('/api/mop/exceptions/bills').json()['rows'] if r['Txn 1']]
    assert len(suggested) <= 1                                                     # never the same transaction against two bills (CLAUDE.md 6.20)


def _stub_match(monkeypatch, valid=True):
    bill = {'business_date': '2026-01-01', 'store': 'DEMO-A', 'bill_no': 'BILL-1', 'mop': 'PAYTM EDC', 'amount': 500.0}
    monkeypatch.setattr(mm, 'find_bill_for_match', lambda s, run_id, n: (bill, True, ''))
    monkeypatch.setattr(mm, 'targeted_pool_many', lambda refs, **k: pd.DataFrame())
    verdict = SimpleNamespace(ok=valid, case=mm.CASE_CLEAN if valid else mm.CASE_DISCREPANT, problems=[] if valid else ['amount differs: 400.00 against 500.00'],
                              gateway='paytm', txn={'amount': 400.0, 'store': 'DEMO-A'})
    monkeypatch.setattr(mm, 'validate_by_id', lambda *a, **k: verdict)
    recorded = []
    monkeypatch.setattr(mm, 'record', lambda *a, **k: recorded.append((a, k)) or SimpleNamespace(id=1))
    return recorded


def test_typing_a_clean_transaction_records_the_match_as_the_signed_in_person(setup, monkeypatch):
    c, _ = setup
    h = login(c)
    recorded = _stub_match(monkeypatch)
    r = c.post('/api/mop/exceptions/match', headers=h, json={'run_id': 1, 'bill_no': 'BILL-1', 'txn1': "'TXN-AAA"})
    assert r.status_code == 200 and 'Matched BILL-1 to TXN-AAA' in r.json()['message']        # the leading apostrophe Excel adds is stripped
    args, kwargs = recorded[0]
    assert args[4] == 'manual_match_by_bill' and args[5] == 'Fictional Operator' and kwargs['source'] == 'inline'


def test_a_transaction_that_does_not_validate_is_refused_with_its_reasons_and_nothing_is_recorded(setup, monkeypatch):
    c, _ = setup
    h = login(c)
    recorded = _stub_match(monkeypatch, valid=False)
    r = c.post('/api/mop/exceptions/match', headers=h, json={'run_id': 1, 'bill_no': 'BILL-1', 'txn1': 'TXN-AAA'})
    assert r.status_code == 422 and 'amount differs' in r.json()['detail'] and recorded == []


def test_matching_is_pinned_to_the_latest_completed_run(setup):
    c, f = setup
    h = login(c)
    from datetime import datetime
    from mop_reco.db import Run
    with f() as s:
        s.add(Run(id=2, started_at=datetime(2026, 1, 2), finished_at=datetime(2026, 1, 2), business_dates=json.dumps(['2026-01-01']), status='completed'))
        s.commit()
    r = c.post('/api/mop/exceptions/match', headers=h, json={'run_id': 1, 'bill_no': 'BILL-1', 'txn1': 'TXN-AAA'})
    assert r.status_code == 409 and 'latest completed run' in r.json()['detail']


def _cells(content: bytes) -> list:
    frame = pd.read_excel(io.BytesIO(content), header=None, dtype=str)
    return [str(v) for v in frame.values.ravel() if str(v) != 'nan']


def test_exception_table_exports_carry_the_pairing_columns_but_never_the_screen_only_ones(setup):
    c, f = setup
    _seed_pair(f)
    login(c)
    r = c.get('/api/mop/exceptions/bills/export')
    assert r.status_code == 200, r.text
    cells = _cells(r.content)
    assert 'Txn 1' in cells and 'TXN-AAA' in cells                                # the suggestion travels with the file
    assert 'More' not in cells and 'Match' not in cells                           # screen affordances are never data
    t = c.get('/api/mop/exceptions/transactions/export')
    assert t.status_code == 200 and 'TXN-AAA' in _cells(t.content)


# ------------------------------------------------------------------------------------------------ Exceptions: the filled table, uploaded

BILLS = {'BILL-1': 500.0, 'BILL-2': 777.0}


def _seed_real(factory):
    """Two open bills with their REAL exception keys (an upload finds a bill's exception by key) and one transaction."""
    from mop_reco.exceptions import bill_exception_key
    for number, amount in BILLS.items():
        _exc(factory, bill_exception_key('2026-01-01', 'DEMO-A', number, 'PAYTM EDC'), 'bill_not_matched', 'DEMO-A', amount, {'bill_no': number, 'mop': 'PAYTM EDC'})
    _exc(factory, 'paytm|TXN-AAA', 'unmapped_gateway_transaction', 'DEMO-A', 500.0, {'gateway': 'paytm', 'transaction_id': 'TXN-AAA'}, time='10:00:00')


def _stub_engine(monkeypatch, valid=True):
    """The bill lookup answers per bill number; the validator and the recorder are stubs, so only the upload's own rules are under test."""
    monkeypatch.setattr(mm, 'find_bill_for_match', lambda s, run_id, n: (
        ({'business_date': '2026-01-01', 'store': 'DEMO-A', 'bill_no': n, 'mop': 'PAYTM EDC', 'amount': BILLS[n]}, True, '') if n in BILLS else (None, False, f'bill {n} not found')))
    monkeypatch.setattr(mm, 'targeted_pool_many', lambda refs, **k: pd.DataFrame())
    monkeypatch.setattr(mm, 'targeted_pool', lambda ref, **k: pd.DataFrame())
    problems = [] if valid else ['amount differs: 400.00 against 500.00']
    monkeypatch.setattr(mm, 'validate_by_id', lambda *a, **k: SimpleNamespace(ok=valid, case=mm.CASE_CLEAN if valid else mm.CASE_DISCREPANT, problems=problems,
                                                                             gateway='paytm', txn={}, date_lag_note=''))
    recorded = []
    monkeypatch.setattr(mm, 'record', lambda *a, **k: recorded.append(a) or SimpleNamespace(id=1))
    return recorded


def _fill(content: bytes, edits: dict) -> bytes:
    """The export with cells typed against named bills - what a person does in Excel. The header block above the table is kept."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(content))
    ws = wb[wb.sheetnames[0]]
    head = next(r for r in range(1, ws.max_row + 1) if 'bill_no' in [str(x.value) for x in ws[r]])
    names = [str(x.value) for x in ws[head]]
    for r in range(head + 1, ws.max_row + 1):
        bill = str(ws.cell(r, names.index('bill_no') + 1).value)
        for col, val in edits.get(bill, {}).items():
            ws.cell(r, names.index(col) + 1).value = val
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _post_upload(c, h, body, kind='bills', confirm=False, expect=-1, run_id=1):
    files = {'file': ('table.xlsx', body, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')}
    return c.post(f'/api/mop/exceptions/{kind}/upload', headers=h, files=files,
                  data={'run_id': str(run_id), 'confirm': 'true' if confirm else 'false', 'expect_accepted': str(expect)})


def test_a_filled_table_is_checked_first_and_writes_nothing_until_confirmed(setup, monkeypatch):
    c, f = setup
    _seed_real(f)
    h = login(c)
    recorded = _stub_engine(monkeypatch)
    body = _fill(c.get('/api/mop/exceptions/bills/export').content, {'BILL-2': {'remark': 'chasing the gateway'}})
    out = _post_upload(c, h, body).json()
    assert out['applied'] is False and out['rejected'] == 0 and out['can_apply'] is True
    assert out['actions'] == {'match': 1, 'refund': 0, 'remark': 1}       # BILL-1 carries the system's own suggestion (TXN-AAA), BILL-2 a remark
    assert recorded == []                                                 # a check never writes


def test_a_bills_file_applies_the_rows_that_pass_and_leaves_the_rejected_one_open(setup, monkeypatch):
    c, f = setup
    _seed_real(f)
    h = login(c)
    recorded = _stub_engine(monkeypatch, valid=False)
    body = _fill(c.get('/api/mop/exceptions/bills/export').content, {'BILL-2': {'remark': 'fine'}})
    check = _post_upload(c, h, body).json()
    assert check['rejected'] == 1 and check['accepted'] == 1 and check['can_apply'] is True
    assert any('amount differs' in str(row['why']) for row in check['rows'])
    done = _post_upload(c, h, body, confirm=True, expect=check['accepted'])
    assert done.status_code == 200, done.text
    assert done.json()['counts']['remarks'] == 1 and done.json()['counts']['matched'] == 0
    assert recorded == []                                                 # the rejected match was not recorded; the acceptable remark row was


def test_a_clean_file_applies_in_one_step_and_a_changed_check_is_refused(setup, monkeypatch):
    c, f = setup
    _seed_real(f)
    h = login(c)
    recorded = _stub_engine(monkeypatch)
    body = _fill(c.get('/api/mop/exceptions/bills/export').content, {'BILL-2': {'remark': 'chasing the gateway'}})
    check = _post_upload(c, h, body).json()
    stale = _post_upload(c, h, body, confirm=True, expect=check['accepted'] + 5)
    assert stale.status_code == 409 and recorded == []                    # checks differently from what was reviewed: nothing written
    done = _post_upload(c, h, body, confirm=True, expect=check['accepted'])
    assert done.status_code == 200, done.text
    counts = done.json()['counts']
    assert done.json()['applied'] is True and counts['matched'] == 1 and counts['remarks'] == 1 and len(recorded) == 1
    assert _post_upload(c, h, body).json()['actions']['remark'] == 0      # the remark is recorded now: that row is unchanged


def test_a_file_that_is_not_the_table_is_refused_with_the_reason_and_needs_sign_in(setup):
    c, _ = setup
    h = login(c)
    junk = io.BytesIO()
    pd.DataFrame({'a': [1]}).to_excel(junk, index=False)
    r = _post_upload(c, h, junk.getvalue())
    assert r.status_code == 422 and 'does not look like' in r.json()['detail']
    c.cookies.clear()
    assert _post_upload(c, {}, junk.getvalue()).status_code in (401, 403)   # no session, no CSRF token: refused before anything is read


def test_a_filled_transactions_table_matches_by_the_bill_typed_and_never_by_both_match_and_refund(setup, monkeypatch):
    c, f = setup
    _seed_real(f)
    h = login(c)
    recorded = _stub_engine(monkeypatch)
    monkeypatch.setattr(mm, 'validate', lambda *a, **k: SimpleNamespace(ok=True, case=mm.CASE_CLEAN, problems=[], gateway='paytm', txn={}, date_lag_note=''))
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(c.get('/api/mop/exceptions/transactions/export').content))
    ws = wb[wb.sheetnames[0]]
    head = next(r for r in range(1, ws.max_row + 1) if 'transaction_id' in [str(x.value) for x in ws[r]])
    names = [str(x.value) for x in ws[head]]
    ws.cell(head + 1, names.index('matched_bill') + 1).value = 'BILL-1'
    out = io.BytesIO()
    wb.save(out)
    ok = _post_upload(c, h, out.getvalue(), kind='transactions').json()
    assert ok['accepted'] == 1 and ok['rejected'] == 0 and ok['actions']['match'] == 1
    ws.cell(head + 1, names.index('customer_name') + 1).value = 'A Customer'            # a match AND a refund on one row
    both = io.BytesIO()
    wb.save(both)
    bad = _post_upload(c, h, both.getvalue(), kind='transactions').json()
    assert bad['rejected'] == 1 and 'not both' in str(bad['rows'])
    assert recorded == []


# ------------------------------------------------------------------------------------------------ Store task summary on the Summary (2026-12-03)

def _task(factory, tid, kind, store, amount, status='open', date='2026-01-01'):
    with factory() as s:
        s.add(StoreTask(id=tid, task_key=f'summary-{tid}', task_type=kind, store=store, business_date=date, amount=amount,
                        raised_on=date, due_by=date, status=status, detail='{}'))
        s.commit()


def test_the_task_summary_counts_live_tasks_by_type_with_their_stores_and_value(setup):
    c, f = setup                                         # the fixture already holds one live high-float task on DEMO-A (Rs 10,000)
    _task(f, 10, 'open_bill', 'DEMO-A', 500.0)
    _task(f, 11, 'open_bill', 'DEMO-A', 250.0, status='replied')
    _task(f, 12, 'open_bill', 'DEMO-B', 700.0)
    _task(f, 13, 'open_bill', 'DEMO-B', 9999.0, status='closed')   # closed: not live, never counted
    _task(f, 14, 'cms_not_done', 'DEMO-A', 4000.0)
    login(c)
    rows = {r['type']: r for r in c.get('/api/mop/summary/task-types').json()['rows']}
    assert rows['open_bill'] == {'type': 'open_bill', 'label': 'Open bill', 'stores': 2, 'tasks': 3, 'value': 1450.0, 'amount': 1450.0}
    assert rows['cms_not_done']['stores'] == 1 and rows['cms_not_done']['tasks'] == 1 and rows['cms_not_done']['value'] == 4000.0
    assert rows['high_float']['tasks'] == 1 and rows['high_float']['value'] is None      # a float has no single value to total: shown as a dash
    assert rows['high_float']['amount'] == 10000.0 and rows['open_bill']['amount'] == 1450.0   # the Store Task tab shows the float figure too
    assert [r['type'] for r in c.get('/api/mop/summary/task-types').json()['rows']] == ['open_bill', 'cms_not_done', 'high_float']


def test_a_task_type_opens_store_by_store_biggest_volume_first_and_follows_the_store_filter(setup):
    c, f = setup
    _task(f, 10, 'open_bill', 'DEMO-A', 500.0)
    _task(f, 12, 'open_bill', 'DEMO-B', 700.0)
    _task(f, 13, 'open_bill', 'DEMO-B', 100.0)
    login(c)
    body = c.get('/api/mop/summary/task-types/open_bill').json()
    assert [(r['store'], r['tickets'], r['volume']) for r in body['rows']] == [('DEMO-B', 2, 800.0), ('DEMO-A', 1, 500.0)]
    assert body['total_tickets'] == 3 and body['total_volume'] == 1300.0
    assert body['group'] == 'Edc other tranx'                    # the heading the store-wise table carries over its two columns (as on the old Summary)
    assert c.get('/api/mop/summary/task-types/cms_not_done').json()['group'] == 'Cms not deposit'
    assert c.get('/api/mop/summary/task-types/high_float').json()['group'] == 'High float'
    one = c.get('/api/mop/summary/task-types/open_bill?store=DEMO-A').json()
    assert [r['store'] for r in one['rows']] == ['DEMO-A']
    assert {r['type']: r['stores'] for r in c.get('/api/mop/summary/task-types?store=DEMO-A').json()['rows']}['open_bill'] == 1


def test_the_task_summary_refuses_an_unknown_type_and_needs_a_sign_in(setup):
    c, _ = setup
    assert c.get('/api/mop/summary/task-types').status_code == 401
    login(c)
    assert c.get('/api/mop/summary/task-types/not_a_type').status_code == 404


def test_the_store_wise_task_summary_has_one_row_per_store_with_three_groups_and_a_total(setup):
    c, f = setup                                         # the fixture holds one live high-float task on DEMO-A (Rs 10,000)
    _task(f, 10, 'open_bill', 'DEMO-A', 500.0)
    _task(f, 11, 'open_bill', 'DEMO-A', 250.0, status='replied')
    _task(f, 12, 'open_bill', 'DEMO-B', 700.0)
    _task(f, 13, 'open_bill', 'DEMO-B', 9999.0, status='closed')   # closed: not live, never counted
    _task(f, 14, 'cms_not_done', 'DEMO-A', 4000.0)
    login(c)
    body = c.get('/api/mop/summary/task-stores').json()
    assert [g['label'] for g in body['groups']] == ['Edc other tranx', 'High float', 'Cms not deposit']
    rows = {r['store']: r for r in body['rows']}
    assert {k: v for k, v in rows['DEMO-A'].items() if k != 'aging'} == {'store': 'DEMO-A', 'cells': [[2, 750.0], [1, 10000.0], [1, 4000.0]]}
    assert {k: v for k, v in rows['DEMO-B'].items() if k != 'aging'} == {'store': 'DEMO-B', 'cells': [[1, 700.0], [0, 0.0], [0, 0.0]]}
    assert body['total'] == [[3, 1450.0], [1, 10000.0], [1, 4000.0]]
    assert [r['store'] for r in body['rows']] == ['DEMO-A', 'DEMO-B']          # store order
    assert [r['store'] for r in c.get('/api/mop/summary/task-stores?store=DEMO-B').json()['rows']] == ['DEMO-B']
    login_out = c.get('/api/mop/summary/task-stores')
    assert login_out.status_code == 200


# ------------------------------------------------------------------------------------------------ Summary exception strip (UI-1)

STRIP = '/api/mop/summary/exception-strip'


def _ptc(tmp_path, monkeypatch, rows, day='2026-01-01'):
    """Write one PTC warehouse partition (store, head, amount, plus a column the endpoint must not need) and point the engines at it."""
    from mop_reco import store_sheet_source as source
    wh = tmp_path / 'warehouse'
    (wh / 'ptc').mkdir(parents=True)
    monkeypatch.setattr(source, 'WAREHOUSE', wh)
    pd.DataFrame(rows, columns=['store', 'head', 'amount']).assign(voucher_no='V').to_parquet(wh / 'ptc' / f'{day}.parquet')


def _strip_task(factory, key, kind, store, status='open', amount=100.0):
    with factory() as s:
        s.add(StoreTask(task_key=key, task_type=kind, store=store, business_date='2026-01-01', amount=amount, raised_on='2026-01-01',
                        due_by='2026-01-02', status=status, detail='{}'))
        s.commit()


def _seed_strip(factory):
    _exc(factory, 'sb1', 'bill_not_matched', 'DEMO-A', 500.0, {'bill_no': 'BILL-1', 'mop': 'PAYTM EDC'})
    _exc(factory, 'sb2', 'bill_not_matched', 'DEMO-A', 250.0, {'bill_no': 'BILL-2', 'mop': 'PAYTM EDC'})
    _exc(factory, 'sb3', 'ambiguous_edc_other', 'DEMO-B', 100.0, {'bill_no': 'BILL-3', 'mop': 'EDC OTHER'})
    _exc(factory, 'sb4', 'bill_not_matched', 'DEMO-C', 9000.0, {'bill_no': 'BILL-4', 'mop': 'PAYTM EDC'})
    with factory() as s:
        s.query(Exception_).filter_by(exception_key='sb3').update({'status': 'under_investigation'})
        s.query(Exception_).filter_by(exception_key='sb4').update({'status': 'closed'})          # must not count
        s.commit()
    _strip_task(factory, 'cms1', 'cms_not_done', 'DEMO-A')
    _strip_task(factory, 'cms2', 'cms_not_done', 'DEMO-A', status='replied')
    _strip_task(factory, 'cms3', 'cms_not_done', 'DEMO-C', status='closed')                           # not live: must not count


PTC_ROWS = [['DEMO-A', 'Cashier Short/Excess', -6000.0],                                         # net shortage 6,000: counts
            ['DEMO-B', 'Cashier Short/Excess', -4000.0],                                         # below the 5,000 default
            ['DEMO-C', 'Cashier Short/Excess', 3000.0],                                          # an excess
            ['DEMO-A', 'Cash/CMS Deposit', -90000.0], ['DEMO-B', 'Petty Cash', -9999.0],
            ['DEMO-B', 'cashier short/excess', -50000.0]]                                        # other case: exact match only


def test_exception_strip_counts_distinct_stores_per_category(setup, tmp_path, monkeypatch):
    c, f = setup
    _seed_strip(f)
    _ptc(tmp_path, monkeypatch, PTC_ROWS)
    login(c)
    r = c.get(STRIP)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['cash_short_excess'] == {'stores': 1, 'net_shortage': 6000.0, 'threshold': 5000.0}
    assert body['bills_pending'] == {'stores': 2, 'lines': 3, 'amount': 850.0}
    assert body['others'] == {'stores': 1, 'tasks': 2, 'label': 'CMS not done'}
    assert body['open_exceptions'] == 3


def test_exception_strip_respects_the_configured_threshold(setup, tmp_path, monkeypatch):
    from api_v2 import create_app
    from fastapi.testclient import TestClient
    c, f = setup
    _ptc(tmp_path, monkeypatch, PTC_ROWS)
    cfg = SimpleNamespace(raw={'exception_strip': {'cash_short_threshold': 3000}}, base_dir=tmp_path, sources={}, encoding_for=lambda key: 'utf-8')
    with TestClient(create_app(f, cfg, ORIGIN), raise_server_exceptions=False) as c2:
        login(c2)
        body = c2.get(STRIP).json()
    assert body['cash_short_excess'] == {'stores': 2, 'net_shortage': 10000.0, 'threshold': 3000.0}      # DEMO-B (-4,000) now counts


def test_exception_strip_follows_the_store_filter(setup, tmp_path, monkeypatch):
    c, f = setup
    _seed_strip(f)
    _ptc(tmp_path, monkeypatch, PTC_ROWS)
    login(c)
    body = c.get(STRIP + '?store=DEMO-B').json()
    assert body['cash_short_excess']['stores'] == 0 and body['cash_short_excess']['net_shortage'] == 0.0
    assert body['bills_pending'] == {'stores': 1, 'lines': 1, 'amount': 100.0}
    assert body['others']['stores'] == 0 and body['others']['tasks'] == 0 and body['open_exceptions'] == 1
    body = c.get(STRIP + '?store=DEMO-A').json()
    assert body['cash_short_excess']['stores'] == 1 and body['bills_pending'] == {'stores': 1, 'lines': 2, 'amount': 750.0}
    assert body['others']['stores'] == 1 and body['open_exceptions'] == 2


def test_open_exceptions_counts_every_type_open_and_under_investigation(setup):
    c, f = setup
    _exc(f, 'o1', 'bill_not_matched', 'DEMO-A', 1.0, {})
    _exc(f, 'o2', 'unmapped_gateway_transaction', 'DEMO-B', 1.0, {})
    _exc(f, 'o3', 'original_txn_not_found', 'DEMO-B', 1.0, {})
    _exc(f, 'o4', 'bill_not_matched', 'DEMO-A', 1.0, {})
    _exc(f, 'o5', 'bill_not_matched', 'DEMO-A', 1.0, {})
    _exc(f, 'o6', 'bill_not_matched', 'DEMO-A', 1.0, {}, date='2025-12-31')               # outside the period
    with f() as s:
        s.query(Exception_).filter_by(exception_key='o3').update({'status': 'under_investigation'})
        s.query(Exception_).filter_by(exception_key='o4').update({'status': 'closed'})
        s.query(Exception_).filter_by(exception_key='o5').update({'status': 'auto_resolved'})
        s.commit()
    login(c)
    body = c.get(STRIP + '?date_from=2026-01-01&date_to=2026-01-01').json()
    assert body['open_exceptions'] == 3                                                   # o1, o2, o3
    assert body['bills_pending']['lines'] == 1                                            # only the not-received type; the others are not added in


def test_exception_strip_needs_a_sign_in_and_is_cached(setup, tmp_path, monkeypatch):
    import api_v2_gaps
    c, f = setup
    _ptc(tmp_path, monkeypatch, PTC_ROWS)
    assert c.get(STRIP).status_code == 401
    login(c)
    calls = []
    original = api_v2_gaps.cash_short_net_by_store

    def counting(*a, **k):
        calls.append(1)
        return original(*a, **k)
    monkeypatch.setattr(api_v2_gaps, 'cash_short_net_by_store', counting)
    first, second = c.get(STRIP), c.get(STRIP)
    assert first.status_code == 200 and len(calls) == 1 and first.content == second.content



def test_exception_strip_with_no_data_is_zeros_not_an_error(setup, tmp_path, monkeypatch):
    from mop_reco import store_sheet_source as source
    c, _ = setup
    monkeypatch.setattr(source, 'WAREHOUSE', tmp_path / 'no-such-warehouse')
    login(c)
    r = c.get(STRIP)
    assert r.status_code == 200, r.text
    assert r.json() == {'cash_short_excess': {'stores': 0, 'net_shortage': 0.0, 'threshold': 5000.0},
                        'bills_pending': {'stores': 0, 'lines': 0, 'amount': 0.0},
                        'others': {'stores': 0, 'tasks': 0, 'label': 'CMS not done'}, 'open_exceptions': 0}


def test_aging_buckets_put_an_age_in_exactly_one_bucket_and_never_drop_one():
    from mop_reco import store_task_aging as t
    assert [t.bucket_index(a) for a in (0, 7, 8, 30, 31, 400)] == [0, 0, 1, 1, 2, 2]
    assert t.bucket_index(-3) == 0                                   # a future-dated task is kept, in the first bucket


def test_the_task_summary_carries_aging_from_the_business_date_and_it_adds_up(setup):
    from datetime import date as _d
    c, f = setup                                                     # the fixture's live task and these are all dated 2026-01-01
    _task(f, 10, 'open_bill', 'DEMO-A', 500.0)
    _task(f, 12, 'open_bill', 'DEMO-B', 700.0)
    _task(f, 13, 'open_bill', 'DEMO-B', 9999.0, status='closed')     # closed: no age shown
    login(c)
    body = c.get('/api/mop/summary/task-stores').json()
    age = (_d.today() - _d(2026, 1, 1)).days
    assert body['aging_buckets'] == ['0-7 days', '8-30 days', '31+ days']
    rows = {r['store']: r for r in body['rows']}
    assert rows['DEMO-A']['aging'] == {'oldest': age, 'buckets': [0, 0, 2]}
    assert rows['DEMO-B']['aging'] == {'oldest': age, 'buckets': [0, 0, 1]}
    # every live ticket is in exactly one bucket: bucket totals equal ticket totals
    assert sum(body['aging_total']['buckets']) == sum(n for n, _v in body['total']) == 3
    assert body['aging_total']['oldest'] == age


def _static(controls_hold=True):
    return {'controls': [('a', 'C = D + E', controls_hold, 'ok')], 'notes': [], 'excluded': pd.DataFrame(), 'contribution': pd.DataFrame(),
            'other_types': pd.DataFrame(columns=['type', 'rows', 'value', 'feeds_J']), 'cms_type_totals': pd.DataFrame(), 'unresolved_pickups': pd.DataFrame()}


def test_the_by_date_table_exports_as_the_audited_five_tab_workbook_from_the_rows_on_screen(setup, monkeypatch):
    from mop_reco import store_sheet_source as src
    c, f = setup
    _high_float_store(f)
    monkeypatch.setattr(src, 'load_static', lambda run: _static())
    login(c)
    r = c.get('/api/mop/summary/by-date/export')                       # must not be read as a date by /summary/by-date/{day}
    assert r.status_code == 200 and 'store-wise-by-date_' in r.headers['content-disposition']
    book = pd.read_excel(io.BytesIO(r.content), sheet_name=None, header=None, dtype=str)
    assert len(book) == 5
    text = ' '.join(str(v) for sheet in book.values() for v in sheet.values.ravel())
    assert 'DEMO-A' in text and 'DEMO-B' in text and 'HOLDS' in text


def test_the_by_date_export_says_so_when_the_run_has_no_stored_controls_and_needs_sign_in(setup, monkeypatch):
    from mop_reco import store_sheet_source as src
    c, f = setup
    assert c.get('/api/mop/summary/by-date/export').status_code == 401
    login(c)
    monkeypatch.setattr(src, 'load_static', lambda run: None)
    r = c.get('/api/mop/summary/by-date/export')
    assert r.status_code == 409 and 're-run' in r.json()['detail']


def test_every_store_day_of_the_period_comes_in_one_answer_for_expand_all(setup):
    c, f = setup
    _high_float_store(f)
    login(c)
    r = c.get('/api/mop/summary/by-date/stores')                       # not read as a date by /summary/by-date/{day}
    assert r.status_code == 200
    body = r.json()
    assert body['columns'][0] == 'total_sale' and body['columns'][-1] == 'closing_balance' and len(body['columns']) == 11
    assert [(row[0], row[1]) for row in body['rows']] == [('2026-01-01', 'DEMO-A'), ('2026-01-01', 'DEMO-B')]
    assert all(len(row) == 13 for row in body['rows'])
    day = {row['store']: row for row in c.get('/api/mop/summary/by-date/2026-01-01').json()['rows']}
    for row in body['rows']:                                            # the same figures the one-date answer gives
        assert [float(v) for v in row[2:]] == [float(day[row[1]][k]) for k in body['columns']]


def test_the_all_stores_answer_needs_sign_in(setup):
    c, f = setup
    assert c.get('/api/mop/summary/by-date/stores').status_code == 401


@pytest.mark.parametrize('kind', ['bills', 'transactions'])
def test_the_upload_template_is_the_tables_columns_and_reads_back_with_the_uploads_own_reader(setup, kind):
    import io
    import openpyxl
    from mop_reco import exception_tables as et, table_upload as tu
    c, f = setup
    assert c.get(f'/api/mop/exceptions/{kind}/template').status_code in (401, 403)          # signed in only
    login(c)
    r = c.get(f'/api/mop/exceptions/{kind}/template')
    assert r.status_code == 200 and f'exception_{kind}_upload_template.xlsx' in r.headers['content-disposition']
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames[1] == 'How to fill'                                              # sheet 1 is the one the upload reads
    expected = et.bill_columns(pairing=True, screen=False) if kind == 'bills' else list(et.TXN_COLUMNS)
    assert [c_.value for c_ in wb.worksheets[0][1]] == expected and wb.worksheets[0].max_row == 1   # names only, no data
    text = ' '.join(str(v.value) for row in wb['How to fill'].iter_rows() for v in row if v.value)
    assert ('Txn 2' in text and 'Txn 1' in text) if kind == 'bills' else ('matched_bill' in text and 'zoho_no' in text)
    assert len(tu.read_table_file(r.content, 'template.xlsx', expected)) == 0               # accepted by the real reader, with no rows
