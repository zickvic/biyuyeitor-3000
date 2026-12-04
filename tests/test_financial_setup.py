import json
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import Mock, patch
import pytest
from app.financial_setup import prepare
from app import setup_cli

NOW=datetime(2027,1,1,tzinfo=timezone.utc)
def cfg(): return json.loads(Path('examples/financial_setup.json').read_text())
def test_preview():
    data,summary=prepare(cfg(),NOW)
    assert str(summary['net_worth'])=='62000.00'
    assert str(summary['income'])=='0.00'
    assert data['settings']['account_names']['cash']=='Efectivo'
    assert data['accounts'][5]['payment_account']=='santander_debit'
@pytest.mark.parametrize('field,value',[('opening','-1'),('opening','1.001'),('opening','NaN'),('opening',1),('last4',['12345']),('last4',['1111','1111']),('id','@bad'),('name','')])
def test_invalid_account(field,value):
    c=cfg(); c['accounts'][0][field]=value
    with pytest.raises(ValueError): prepare(c,NOW)
def test_duplicate_alias():
    c=cfg(); c['accounts'].append(dict(c['accounts'][0],id='other'))
    with pytest.raises(ValueError): prepare(c,NOW)
@pytest.mark.parametrize('target',['nu_debit','missing','nu_credit',None])
def test_invalid_payment(target):
    c=cfg(); c['accounts'][5]['payment_account']=target
    with pytest.raises(ValueError): prepare(c,NOW)
def test_future():
    c=cfg(); c['activated_at']='2028-01-01T00:00:00Z'
    with pytest.raises(ValueError): prepare(c,NOW)
def test_no_timezone():
    c=cfg(); c['activated_at']='2026-12-01T00:00:00'
    with pytest.raises(ValueError): prepare(c,NOW)
def test_preview_no_store(monkeypatch):
    monkeypatch.setattr('sys.argv',['setup_cli','--input','examples/financial_setup.json'])
    with patch.object(setup_cli.Store,'from_env') as store:
        setup_cli.main(); store.assert_not_called()
def test_apply_refuses_public_fixture(monkeypatch):
    monkeypatch.setattr('sys.argv',['setup_cli','--input','examples/financial_setup.json','--apply'])
    with patch.object(setup_cli.Store,'from_env') as store:
        with pytest.raises(SystemExit): setup_cli.main()
        store.assert_not_called()
