"""The click-through breakdowns of the V2 Summary (2026-12-02): date-wise -> store-wise -> bill-wise sale, and store-wise MDR for card / UPI / digital.
Synthetic data in a temporary warehouse and a temporary SQLite database only."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api_v2 import setup, login  # noqa: E402,F401
from mop_reco import store_sheet_source as source  # noqa: E402
from mop_reco.db import ManualMatch, MopDayAgg, R1BillLine  # noqa: E402

D = '2026-01-01'


def _pos(rows):
    cols = ['bill_no', 'site_ref', 'store', 'mop', 'mop_class', 'amount', 'created_by', 'bill_time', 'in_sale_universe', 'paytm_ref', 'axis_ref', 'bajaj_ref', 'line_seq']
    return pd.DataFrame(rows, columns=cols)


@pytest.fixture
def world(setup, tmp_path, monkeypatch):
    c, f = setup
    wh = tmp_path / 'warehouse'
    for name in ('pos_bill_wise', 'paytm_settlement', 'axis_edc', 'bajaj'):
        (wh / name).mkdir(parents=True)
    monkeypatch.setattr(source, 'WAREHOUSE', wh)
    from api_v2_drill import _cache
    _cache.items.clear()
    _pos([
        ['B1', 'S-1', 'DEMO-A', 'Cash', 'cash', 40000.0, 'CASH1', '10:00:00', True, None, None, None, 1],
        ['B2', 'S-2', 'DEMO-A', 'PAYTM EDC', 'digital', 1000.0, 'CASH1', '11:00:00', True, 'P1', None, None, 1],
        ['B3', 'S-3', 'DEMO-A', 'PAYTM EDC', 'digital', 500.0, 'CASH2', '12:00:00', True, None, 'A1', None, 1],
        ['B4', 'S-4', 'DEMO-A', 'EDC OTHER', 'digital_noref', 200.0, 'CASH2', '13:00:00', True, None, None, None, 1],
        ['B5', 'S-5', 'DEMO-A', 'Gift Voucher', 'non_settling', 300.0, 'CASH2', '14:00:00', True, None, None, None, 1],
        ['B6', 'S-6', 'DEMO-B', 'Cash', 'cash', 900.0, 'CASH9', '09:00:00', True, None, None, None, 1],
        [None, 'S-7', 'DEMO-A', 'Cash', 'cash', -777.0, 'CASH1', '15:00:00', False, None, None, None, 1],      # not a bill: never in the sale universe
    ]).to_parquet(wh / 'pos_bill_wise' / f'{D}.parquet')
    pd.DataFrame({'transaction_id': ['P1', 'P2', 'P3', 'P4', 'P5'], 'business_date': D, 'store': ['DEMO-A', 'DEMO-A', 'DEMO-B', 'DEMO-A', 'DEMO-A'],
                  'status': ['SUCCESS', 'SUCCESS', 'SUCCESS', 'FAILED', 'SUCCESS'], 'transaction_type': 'ACQUIRING',
                  'payment_mode': ['UPI', 'CREDIT_CARD', 'DEBIT_CARD', 'UPI', 'WALLET'], 'amount': [1000.0, 2000.0, 3000.0, 9999.0, 50.0],
                  'commission': [0.0, 14.0, 21.0, 99.0, 1.0], 'gst': [0.0, 2.52, 3.78, 9.0, 0.1], 'settled_amount': [1000.0, 1983.48, 2975.22, 0.0, 48.9]}
                 ).to_parquet(wh / 'paytm_settlement' / f'{D}.parquet')
    pd.DataFrame({'RRN': ['A1'], 'business_date': D, 'store': ['DEMO-A'], 'GROSS_AMT': [500.0], 'MDR': [3.5], 'GST': [0.63], 'NET_AMT': [495.87]}
                 ).to_parquet(wh / 'axis_edc' / f'{D}.parquet')
    pd.DataFrame({'Transaction Id': ['J1', 'J2'], 'business_date': D, 'store': ['DEMO-A', 'DEMO-A'], 'Transaction Amount': [400.0, 600.0],
                  'Transaction Status': ['Success', 'SUCCESS'], 'Total MDR': [2.0, 3.0], 'Net Amount': [398.0, 597.0]}
                 ).to_parquet(wh / 'bajaj' / f'{D}.parquet')
    with f() as s:
        for store, bucket, sale in [('DEMO-A', 'digital', 2100.0), ('DEMO-A', 'cash', 40000.0), ('DEMO-A', 'gift_voucher', 300.0),
                                    ('DEMO-B', 'cash', 900.0)]:
            exists = s.query(MopDayAgg).filter_by(run_id=1, business_date=D, store=store, bucket=bucket).first()
            if exists:
                exists.sale = sale
            else:
                s.add(MopDayAgg(run_id=1, business_date=D, store=store, bucket=bucket, sale=sale))
        s.add_all([
            R1BillLine(run_id=1, business_date=D, store='DEMO-A', bill_no='B2', line_seq=1, mop='PAYTM EDC', mop_class='digital', amount=1000.0, matched=True, status='matched',
                       matched_gateway='paytm', matched_txn_ref='P1', payment_mode='UPI'),
            R1BillLine(run_id=1, business_date=D, store='DEMO-A', bill_no='B3', line_seq=1, mop='PAYTM EDC', mop_class='digital', amount=500.0, matched=True, status='matched',
                       matched_gateway='axis', matched_txn_ref='A1', payment_mode=None),
            R1BillLine(run_id=1, business_date=D, store='DEMO-A', bill_no='B4', line_seq=1, mop='EDC OTHER', mop_class='digital_noref', amount=200.0, matched=False, status='unmatched'),
            R1BillLine(run_id=1, business_date=D, store='DEMO-A', bill_no='BJ1', line_seq=1, mop='Bajajpay Card', mop_class='digital', amount=400.0, matched=True, status='matched',
                       matched_gateway='bajaj', matched_txn_ref='J1', payment_mode=None),
        ])
        s.commit()
    h = login(c)
    return c, f, h


def test_date_wise_sale_splits_digital_cash_and_other_and_adds_up_to_the_summary_matrix(world):
    c, f, h = world
    body = c.get('/api/mop/drill/sale/dates').json()
    day = body['rows'][0]
    assert day['business_date'] == D and day['bills'] == 6                                  # the no-bill row is not a bill
    assert (day['digital'], day['cash'], day['other'], day['total']) == (2100.0, 40900.0, 300.0, 43000.0)   # 2026-12-07: total = digital + cash; the gift voucher (other) is beside it
    matrix = c.get('/api/mop/summary').json()['matrix']
    assert body['total']['total'] == pytest.approx(matrix['total_sale']['sale'])            # drill-down and matrix can never disagree


def test_store_wise_sale_for_one_date_has_shares_that_add_to_100(world):
    c, f, h = world
    body = c.get(f'/api/mop/drill/sale/stores?business_date={D}').json()
    by = {r['store']: r for r in body['rows']}
    assert by['DEMO-A']['bills'] == 5 and by['DEMO-B']['bills'] == 1 and body['rows'][0]['store'] == 'DEMO-A'
    assert sum(r['share_pct'] for r in body['rows']) == pytest.approx(100.0)
    assert body['total']['total'] == 43000.0
    assert body['bifurcation']['total'] == 43000.0 and body['bifurcation']['excluded'][0] == {'key': 'gift_voucher', 'label': 'Gift voucher redeemed', 'amount': 300.0}


def test_store_wise_sale_carries_each_stores_cluster_from_the_store_master(world, monkeypatch):
    # 2026-12-04: a Cluster column. A store the master gives a cluster shows it; one it does not is Unassigned - never guessed.
    from mop_reco import masters_db as masters
    c, f, h = world
    from api_v2_drill import _cache
    monkeypatch.setattr(masters, 'current_rows', lambda session, name: [{'store': 'DEMO-A', 'cluster': 'Patna North', 'region': 'R1'}, {'store': 'DEMO-B', 'cluster': '', 'region': ''}])
    _cache.items.clear()
    body = c.get(f'/api/mop/drill/sale/stores?business_date={D}').json()
    assert {r['store']: r['cluster'] for r in body['rows']} == {'DEMO-A': 'Patna North', 'DEMO-B': 'Unassigned'}


def test_store_wise_sale_still_answers_when_the_store_master_cannot_be_read(world, monkeypatch):
    from mop_reco import masters_db as masters
    c, f, h = world
    from api_v2_drill import _cache
    def boom(session, name):
        raise RuntimeError('master unavailable')
    monkeypatch.setattr(masters, 'current_rows', boom)
    _cache.items.clear()
    r = c.get(f'/api/mop/drill/sale/stores?business_date={D}')
    assert r.status_code == 200 and {x['cluster'] for x in r.json()['rows']} == {'Unassigned'}


def test_a_store_filter_narrows_every_level(world):
    c, f, h = world
    assert [r['store'] for r in c.get(f'/api/mop/drill/sale/stores?business_date={D}&store=DEMO-B').json()['rows']] == ['DEMO-B']
    assert c.get('/api/mop/drill/sale/dates?store=DEMO-B').json()['rows'][0]['total'] == 900.0


def test_bill_wise_rows_carry_status_and_channel_and_skip_non_bills(world):
    c, f, h = world
    body = c.get(f'/api/mop/drill/sale/bills?business_date={D}&target_store=DEMO-A').json()
    by = {r['bill_no']: r for r in body['rows']}
    assert set(by) == {'B1', 'B2', 'B3', 'B4'}                       # the no-bill cash row is excluded (CLAUDE.md 6.13); the gift voucher bill B5 is not part of Total sale (2026-12-07)
    assert (by['B1']['channel'], by['B1']['status']) == ('cash', 'Cash')
    assert (by['B2']['channel'], by['B2']['status'], by['B2']['reference']) == ('upi', 'Matched', 'P1')
    assert (by['B3']['channel'], by['B3']['status']) == ('card', 'Matched')                     # Axis is card whatever the MOP name says
    assert (by['B4']['channel'], by['B4']['status']) == ('upi', 'Not matched')                  # provisional UPI until matched
    assert body['total'] == pytest.approx(41700.0)


def test_a_manual_match_shows_on_the_bill_row(world):
    c, f, h = world
    with f() as s:
        s.add(ManualMatch(bill_key='k', business_date=D, store='DEMO-A', bill_no='B4', mop='EDC OTHER', amount=200.0, gateway='paytm', transaction_ref='P2',
                          status='matched_manual', lifecycle='active', validation_case='a', validation_detail='{}', reason_code='bulk_upload', operator='t', created_at=pd.Timestamp(D).to_pydatetime()))
        s.commit()
    body = c.get(f'/api/mop/drill/sale/bills?business_date={D}&target_store=DEMO-A').json()
    assert {r['bill_no']: r['status'] for r in body['rows']}['B4'] == 'Matched manually'


def test_bill_wise_refuses_a_store_outside_the_filter_and_a_date_without_data(world):
    c, f, h = world
    assert c.get(f'/api/mop/drill/sale/bills?business_date={D}&target_store=DEMO-A&store=DEMO-B').status_code == 409
    assert c.get('/api/mop/drill/sale/bills?business_date=2025-05-05&target_store=DEMO-A').status_code == 409


def test_card_drill_sums_the_gateways_own_mdr_and_gst(world):
    c, f, h = world
    body = c.get('/api/mop/drill/mdr?mode=card').json()
    rows = {r['store']: r for r in body['rows']}
    # DEMO-A card = Paytm credit card 2000 + Axis 500 + Bajaj card 400 ; DEMO-B card = Paytm debit 3000
    assert rows['DEMO-A']['gross'] == 2900.0 and rows['DEMO-A']['mdr'] == pytest.approx(14.0 + 3.5 + 2.0)
    assert rows['DEMO-A']['gst'] == pytest.approx(2.52 + 0.63) and rows['DEMO-A']['net'] == pytest.approx(1983.48 + 495.87 + 398.0)
    assert rows['DEMO-A']['mdr_pct'] == pytest.approx((14.0 + 3.5 + 2.0) / 2900.0 * 100) and rows['DEMO-B']['gross'] == 3000.0
    assert body['rows'][0]['store'] == 'DEMO-B'                                                 # biggest gross first
    assert body['summary']['gross'] == 5900.0 and body['summary']['mdr_plus_gst'] == pytest.approx(body['summary']['mdr'] + body['summary']['gst'])


def test_upi_drill_excludes_failed_and_unknown_modes_and_names_what_it_left_out(world):
    c, f, h = world
    body = c.get('/api/mop/drill/mdr?mode=upi').json()
    assert body['summary']['gross'] == 1000.0                                                   # the FAILED 9,999 and the WALLET 50 are in no figure
    assert any('neither UPI nor card' in n for n in body['notes'])
    assert any('no matched bill' in n for n in body['notes'])                                   # Bajaj J2 has no bill: reported, never guessed


def test_total_digital_combines_both_with_the_split_and_the_unclassified_bajaj(world):
    c, f, h = world
    body = c.get('/api/mop/drill/mdr?mode=digital').json()
    a = {r['store']: r for r in body['rows']}['DEMO-A']
    assert a['upi_gross'] == 1000.0 and a['card_gross'] == 2900.0
    assert a['gross'] == pytest.approx(1000 + 2900 + 600)                                       # + Bajaj J2, unclassified, only here
    assert body['summary']['gross'] == pytest.approx(7500.0)


def test_store_transactions_listing_matches_the_store_row(world):
    c, f, h = world
    body = c.get('/api/mop/drill/mdr/transactions?mode=card&target_store=DEMO-A').json()
    assert body['total'] == 3 and body['summary']['gross'] == 2900.0
    assert {r['txn_id'] for r in body['rows']} == {'P2', 'A1', 'J1'} and all(r['business_date'] == D for r in body['rows'])
    assert c.get('/api/mop/drill/mdr?mode=bogus').status_code == 422


def test_signed_out_cannot_read_a_breakdown(setup):
    c, f = setup
    assert c.get('/api/mop/drill/sale/dates').status_code == 401


def test_summary_total_sale_excludes_gift_voucher_and_credit_notes_and_the_drill_adds_up_to_it(world):
    # 2026-12-07: Total sale = Total digital + Total cash. The gift voucher (300 in this world) is no longer inside it.
    c, f, h = world
    m = c.get('/api/mop/summary').json()['matrix']
    assert m['total_sale']['sale'] == pytest.approx(m['total_digital']['sale'] + m['total_cash']['sale']) == pytest.approx(43000.0)
    assert m['gift_voucher_redeemed'] == 300.0                                     # kept as a memo figure, not added
    assert m['total_sale']['receivable'] == pytest.approx(m['total_sale']['sale'] - m['total_sale']['collected'])
    shares = m['upi']['pct'] + m['card']['pct'] + m['total_cash']['pct']
    assert shares == pytest.approx(100.0, abs=0.2)                                  # the shares are taken against the new Total sale
    names = [str(x[0]) for x in m['controls']]
    assert not any('Gift Voucher Redeemed + Credit Note' in n for n in names) and 'UPI + Card + Total cash = Total sale' in names
    assert all(x[1] for x in m['controls'])
    body = c.get('/api/mop/drill/sale/dates').json()
    assert body['total']['total'] == pytest.approx(m['total_sale']['sale'])        # drill-down and matrix can never disagree
    assert body['formula'] == 'Total sale = Total digital + Total cash'


def test_sale_bifurcation_lists_what_is_added_and_what_is_only_shown(world):
    c, f, h = world
    b = c.get('/api/mop/drill/sale/dates').json()['bifurcation']
    assert [(x['key'], x['amount']) for x in b['included']] == [('digital', 2100.0), ('cash', 40900.0)] and b['total'] == 43000.0
    assert [x['key'] for x in b['excluded']] == ['gift_voucher', 'credit_note_received', 'credit_note_issued']
    assert sum(x['amount'] for x in b['excluded']) == 300.0                          # shown beside Total sale, not added into it
    day = c.get(f'/api/mop/drill/sale/stores?business_date={D}').json()['bifurcation']
    assert day['total'] == 43000.0
