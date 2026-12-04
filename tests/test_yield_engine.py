from copy import deepcopy
from decimal import Decimal
import pytest
from app.yield_engine import simulate, prepare_rates, daily_yield


def cfg():
    return dict(opening='10000.00', start='2026-12-01', end='2026-12-03', rates=[dict(effective='2026-12-01',basis=365,tiers=[dict(cap=None,annual_percent='36.5')])])


def test_compound_daily():
    r=simulate(cfg())
    assert r['summary']==dict(confirmed_balance='10000.00',projected_balance='10030.03',unconfirmed_yield='30.03',confirmed_yield='0.00')


def test_marginal_tiers_and_excess():
    r=prepare_rates([dict(effective='2026-12-01',tiers=[dict(cap='10000',annual_percent='36.5'),dict(cap='20000',annual_percent='18.25')])])[0]
    assert daily_yield(Decimal('30000'),r)==Decimal('15.00')
    assert daily_yield(Decimal('15000'),r)==Decimal('12.50')
    assert daily_yield(Decimal('-1'),r)==Decimal('0.00')


def test_confirmed_replaces_estimate():
    c=cfg(); c['confirmed_daily_yield']={'2026-12-01':'8.00','2026-12-02':'0.00'}
    r=simulate(c)
    assert r['summary']==dict(confirmed_balance='10008.00',projected_balance='10018.01',unconfirmed_yield='10.01',confirmed_yield='8.00')
    assert r['days'][0]['estimated_yield'] is None


def test_movements_before_daily_accrual():
    c=cfg(); c['movements']={'2026-12-01':'-5000.00'}
    assert simulate(c)['days'][0]['estimated_yield']=='5.00'


def test_rate_changes_not_retroactive():
    c=cfg(); c['rates'].append(dict(effective='2026-12-02',tiers=[dict(cap=None,annual_percent='0')]))
    assert [d['estimated_yield'] for d in simulate(c)['days']]==['10.00','0.00','0.00']


def test_no_rate_before_start():
    c=cfg(); c['rates'][0]['effective']='2026-12-02'
    with pytest.raises(ValueError): simulate(c)


@pytest.mark.parametrize('value',['NaN','Infinity','-1','101'])
def test_invalid_rate(value):
    c=cfg(); c['rates'][0]['tiers'][0]['annual_percent']=value
    with pytest.raises(ValueError): simulate(c)


def test_invalid_caps():
    c=cfg(); c['rates'][0]['tiers'].append(dict(cap='10000',annual_percent='1'))
    with pytest.raises(ValueError): simulate(c)


def test_duplicate_rate_dates():
    c=cfg(); c['rates'].append(deepcopy(c['rates'][0]))
    with pytest.raises(ValueError): simulate(c)


def test_outside_period():
    c=cfg(); c['movements']={'2026-11-30':'1.00'}
    with pytest.raises(ValueError): simulate(c)


def test_cent_precision():
    c=cfg(); c['opening']='1.001'
    with pytest.raises(ValueError): simulate(c)


def test_basis_360():
    c=cfg(); c['rates'][0]['basis']=360; c['rates'][0]['tiers'][0]['annual_percent']='36'
    assert simulate(c)['days'][0]['estimated_yield']=='10.00'


def test_no_mutation():
    c=cfg(); before=deepcopy(c); simulate(c); assert c==before
