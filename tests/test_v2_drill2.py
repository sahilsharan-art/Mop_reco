"""The rest of the click-through (2026-12-02): bill, transaction, collected, open bills, cash, store-day, vouchers, slips, tasks, manual, refunds.
Synthetic data in a temporary warehouse and a temporary SQLite database only."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api_v2 import setup, login  # noqa: E402,F401
from test_v2_drill import world, D  # noqa: E402,F401
from mop_reco.db import CmsSlip, ManualMatch  # noqa: E402


def get(c, panel, **q):
    qs = '&'.join(f'{k}={v}' for k, v in q.items())
    return c.get(f'/api/mop/drill/p/{panel}?{qs}')


def links(payload):
    """Every link the payload offers: column links and breakdown links."""
    out = [col['link'] for col in (payload.get('table') or {}).get('columns', []) if col.get('link')]
    out += [r['link'] for r in (payload.get('breakdown') or {}).get('rows', []) if r.get('link')]
    return out


def test_bill_is_the_last_leg_with_its_lines_match_and_a_link_to_the_transaction(world):
    c, f, h = world
    p = get(c, 'bill', bill_no='B2', business_date=D, store='DEMO-A').json()
    row = p['table']['rows'][0]
    assert p['table']['total'] == 1000.0 and row['mop'] == 'PAYTM EDC' and row['status'].startswith('Matched') and row['txn_ref'] == 'P1' and row['gateway'] == 'paytm'
    assert any(l.get('panel') == 'txn' for l in links(p))
    cash = get(c, 'bill', bill_no='B1', business_date=D, store='DEMO-A').json()
    assert cash['table']['rows'][0]['status'] == 'Not a gateway payment' and cash['table']['total'] == 40000.0
    assert get(c, 'bill', bill_no='NOPE').status_code == 404


def test_transaction_leg_names_the_bill_it_pays(world):
    c, f, h = world
    r = get(c, 'txn', gateway='paytm', ref='P1')
    assert r.status_code == 200, r.text
    p = r.json()
    assert p['exact']['value'] == 1000.0 and [r['bill_no'] for r in p['table']['rows']] == ['B2']
    facts = {r['label']: r['text'] for r in p['breakdown']['rows']}
    assert facts['Gateway'] == 'paytm' and facts['Net settled'] == '1000.0'
    free = get(c, 'txn', gateway='paytm', ref='P2').json()
    assert free['table']['rows'] == [] and 'No bill is matched' in free['note']
    assert get(c, 'txn', gateway='paytm', ref='NOSUCH').status_code == 404


def test_collected_by_mode_goes_date_then_store_then_bills_with_their_transactions(world):
    c, f, h = world
    card = get(c, 'collected', mode='card').json()
    assert card['exact']['value'] == 900.0                                            # Axis 500 + Bajaj card 400 (Bajaj's mode comes from the bill's MOP)
    assert [r['business_date'] for r in card['table']['rows']] == [D]
    upi = get(c, 'collected', mode='upi', business_date=D).json()
    assert upi['exact']['value'] == 1000.0 and upi['table']['rows'][0]['store'] == 'DEMO-A'
    bills = get(c, 'collected', mode='upi', business_date=D, store='DEMO-A').json()
    assert [r['bill_no'] for r in bills['table']['rows']] == ['B2'] and bills['table']['rows'][0]['txn_ref'] == 'P1'
    assert any(l.get('panel') == 'bill' for l in links(bills)) and any(l.get('panel') == 'txn' for l in links(bills))
    assert get(c, 'collected', mode='bogus').status_code == 422


def test_total_collected_is_digital_plus_cash_without_gift_vouchers_and_each_part_links_on(world):
    c, f, h = world
    p = get(c, 'collected', mode='total').json()
    parts = {r['label'].split(' —')[0]: r['amount'] for r in p['breakdown']['rows']}
    assert p['exact']['value'] == pytest.approx(sum(parts.values()))
    assert not any('Gift' in k for k in parts)                  # a gift voucher is no longer in Total sale, so not in its collected
    assert any('level' in l for l in links(p)) and any(l.get('panel') == 'collected' for l in links(p) if 'panel' in l)


def test_manual_matched_bill_appears_in_collected_and_its_source_can_be_isolated(world):
    c, f, h = world
    with f() as s:
        s.add(ManualMatch(bill_key='k', business_date=D, store='DEMO-A', bill_no='B4', mop='EDC OTHER', amount=200.0, gateway='paytm', transaction_ref='P2', status='matched_manual',
                          lifecycle='active', validation_case='a', validation_detail='{"txn": {"payment_mode": "CREDIT_CARD"}}', reason_code='bulk_upload', operator='t',
                          created_at=pd.Timestamp(D).to_pydatetime()))
        s.commit()
    both = get(c, 'collected', mode='digital').json()['exact']['value']
    system = get(c, 'collected', mode='digital', source='system').json()['exact']['value']
    manual = get(c, 'collected', mode='digital', source='manual').json()['exact']['value']
    assert manual == 200.0 and both == pytest.approx(system + manual)
    assert get(c, 'collected', mode='card', source='manual').json()['exact']['value'] == 200.0          # the matched transaction's own mode decides
    assert get(c, 'manual').json()['table']['rows'][0]['bill_no'] == 'B4'
    after = get(c, 'open-bills').json()                                  # a bill a person matched is no longer open: the figure AND its reasons drop it together
    assert after['exact']['value'] == 0.0 and sum(r['amount'] for r in after['breakdown']['rows']) == 0.0


def test_open_bills_give_real_reasons_then_stores_then_the_bills(world):
    c, f, h = world
    top = get(c, 'open-bills').json()
    assert top['exact']['value'] == 200.0 and top['table']['rows'][0]['store'] == 'DEMO-A' and top['breakdown']['rows']
    assert sum(r['amount'] for r in top['breakdown']['rows']) == pytest.approx(top['exact']['value'])      # the reasons add up to the figure
    bills = get(c, 'open-bills', store='DEMO-A').json()
    assert [r['bill_no'] for r in bills['table']['rows']] == ['B4'] and any(l.get('panel') == 'bill' for l in links(bills))


def test_cash_panel_totals_stores_and_links_each_figure_to_what_it_is_made_of(world):
    c, f, h = world
    p = get(c, 'cash', metric='deposit').json()
    assert p['exact']['value'] == 20000.0 and p['table']['rows'][0]['store'] == 'DEMO-A'
    kinds = {l['panel'] for l in links(p)}
    assert kinds == {'store-days', 'vouchers', 'slips'}
    assert get(c, 'cash', metric='bogus').status_code == 422


def test_store_days_then_the_store_day_ledger_links_to_bills_vouchers_and_slips(world):
    c, f, h = world
    days = get(c, 'store-days', store='DEMO-A').json()
    assert days['table']['rows'][0]['business_date'] == D
    ledger = get(c, 'store-day', store='DEMO-A', business_date=D).json()
    comp = {r['component']: r for r in ledger['table']['rows']}
    assert comp['Cash deposit to CMS']['to']['panel'] == 'vouchers' and comp['Cash sale (POS bills)']['to']['panel'] == 'day-bills'
    assert comp['Cash received (bank credited, by deposit date)']['to']['panel'] == 'slips'
    bills = get(c, 'day-bills', store='DEMO-A', business_date=D, channel='cash').json()
    assert [r['bill_no'] for r in bills['table']['rows']] == ['B1'] and bills['exact']['value'] == 40000.0
    assert get(c, 'store-day', store='DEMO-A', business_date='2020-01-01').status_code == 404


def test_vouchers_and_slips_are_the_last_legs(world):
    c, f, h = world
    from mop_reco import store_sheet_source as source
    (source.WAREHOUSE / 'ptc').mkdir(parents=True, exist_ok=True)
    pd.DataFrame({'store': ['DEMO-A', 'DEMO-A'], 'business_date': D, 'voucher_no': ['V1', 'V2'], 'mode': ['PAYMENT', 'PAYMENT'], 'head': ['Cash/CMS Deposit', 'Tea'],
                  'ledger': ['CMS-RECD.', 'Staff'], 'amount': [-20000.0, -150.0], 'remarks': ['', 'tea'], 'is_deposit': [True, False]}).to_parquet(source.WAREHOUSE / 'ptc' / f'{D}.parquet')
    dep = get(c, 'vouchers', store='DEMO-A', kind='deposit').json()
    assert [r['voucher_no'] for r in dep['table']['rows']] == ['V1'] and dep['exact']['value'] == -20000.0
    exp = get(c, 'vouchers', store='DEMO-A', kind='expense').json()
    assert [r['voucher_no'] for r in exp['table']['rows']] == ['V2']
    with f() as s:
        s.add_all([CmsSlip(run_id=1, row_type='COL', dep_date=D, cr_date=D, store='DEMO-A', slip_no='S1', amount=15000.0, pickup_code='AX1'),
                   CmsSlip(run_id=1, row_type='COL', dep_date=D, cr_date='2026-01-02', store='DEMO-A', slip_no='S2', amount=5000.0, pickup_code='AX1'),
                   CmsSlip(run_id=1, row_type='ADJ.DB.', dep_date=D, cr_date=D, store='DEMO-A', slip_no='S3', amount=999.0, recovered=100.0, pickup_code='AX1')])
        s.commit()
    allslips = get(c, 'slips', store='DEMO-A').json()
    assert {r['slip_no']: r['amount'] for r in allslips['table']['rows']} == {'S1': 15000.0, 'S2': 5000.0, 'S3': -100.0}       # ADJ.DB. subtracts RECOVEREDAMOUNT
    assert [r['slip_no'] for r in get(c, 'slips', store='DEMO-A', lag='0').json()['table']['rows']] == ['S1']
    assert [r['slip_no'] for r in get(c, 'slips', store='DEMO-A', lag='1').json()['table']['rows']] == ['S2']


def test_tasks_refunds_and_unmapped_lists_answer_and_respect_the_store_filter(world):
    c, f, h = world
    t = get(c, 'tasks', type='high_float').json()
    assert t['table']['rows'] and t['table']['rows'][0]['Store'] == 'DEMO-A'
    assert get(c, 'tasks', store='DEMO-B').status_code in (200, 409)
    assert get(c, 'refunds').status_code == 200 and get(c, 'unmapped-txns').status_code == 200
    assert get(c, 'nonsense').status_code == 404
    assert get(c, 'cash', metric='closing', region='Nowhere').status_code == 409
