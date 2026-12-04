from datetime import date
import pytest
from app.yield_management import prepare_schedule, overview

RATE={'account_id':'nu','effective':'2026-12-01','basis':365,'tiers':[{'cap':'25000','annual_percent':'12'},{'cap':None,'annual_percent':'6'}]}
ACCOUNTS=[{'account_id':'nu','kind':'asset','institution':'nu'},{'account_id':'card','kind':'liability','institution':'nu'},{'account_id':'cash','kind':'asset','institution':'cash'}]

def test_schedule():
    assert prepare_schedule(RATE)['p_tiers'][0]['cap']=='25000.00'

def test_invalid_order():
    with pytest.raises(ValueError): prepare_schedule(dict(RATE,tiers=list(reversed(RATE['tiers']))))

def test_forecast():
    a=overview(ACCOUNTS,{'nu':'40000'},[RATE],date(2026,12,4))['accounts'][0]
    assert a['daily']=='10.68'
    assert float(a['forecasts']['365'])>3900
    assert a['balance']=='40000.00'

def test_future_only():
    a=overview(ACCOUNTS,{'nu':'40000'},[dict(RATE,effective='2027-01-01')],date(2026,12,4))['accounts'][0]
    assert a['forecasts'] is None

def test_future_change():
    a=overview(ACCOUNTS,{'nu':'40000'},[RATE,dict(RATE,effective='2026-12-05',tiers=[{'cap':None,'annual_percent':'0'}])],date(2026,12,4))['accounts'][0]
    assert a['forecasts']['30']=='0.00'
