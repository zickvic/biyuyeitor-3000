from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import json
import pytest
from fastapi.testclient import TestClient
from app.settings import account_payload, identification, matches_income
from app.financial_setup import prepare
from app.credit_cards import prepare_card
from app.ledger import Account, Ledger, Journal, Entry, money
from app.dashboard import dashboard
from app.web import app, owner_store

AT='2026-12-01T06:00:00+00:00'
NOW=datetime.fromisoformat('2026-12-05T18:00:00+00:00')
def snapshot():
    return {'profile':{'activated_at':AT},'accounts':[{'account_id':'bank','kind':'asset','institution':'santander','last4':['1111'],'payment_account':None},{'account_id':'card','kind':'liability','institution':'santander','last4':['2222'],'payment_account':'bank'}]}
def request():
    return {'create':True,'opening_at':AT,'account':dict(id='cash',name='Cash',institution='cash',kind='asset',last4=[],opening='1500',payment_account=None)}

def test_opening_payload_and_no_snapshot_reset():
    snap=snapshot(); copy=deepcopy(snap)
    p=account_payload(request(),snap,NOW)
    assert p['p_account']['opening']=='1500.00' and p['p_at']==AT
    assert p['p_expected']==copy and snap==copy
    r=request();r['opening_at']=NOW.isoformat();assert account_payload(r,snap,NOW)['p_at']==NOW.isoformat()
    r['opening_at']='2026-11-30T06:00:00+00:00'
    with pytest.raises(ValueError): account_payload(r,snap,NOW)

def test_edit_preserves_balance_and_empty_aliases():
    r={'create':False,'opening_at':None,'account':dict(id='bank',name='New label',institution='santander',kind='asset',last4=[],opening='0',payment_account=None)}
    assert account_payload(r,snapshot(),NOW)['p_account']['last4']==[]
    r['account']['opening']='1'
    with pytest.raises(ValueError): account_payload(r,snapshot(),NOW)

def test_duplicate_aliases_rejected_but_multiple_empty_allowed():
    r=request();r['account'].update(institution='santander',last4=['1111'])
    with pytest.raises(ValueError,match='duplicada'): account_payload(r,snapshot(),NOW)
    cfg=json.loads(Path('examples/financial_setup.json').read_text());cfg['activated_at']=AT
    for a in cfg['accounts']:a['last4']=['',' ']
    assert all(not a['last4'] for a in prepare(cfg,NOW)[0]['accounts'])

def test_credit_card_without_endings():
    p=dict(id='card',name='Card',credit_limit='1000',cutoff_date=None,due_date=None,payment_account='bank',last4=[],create=False)
    assert prepare_card(p)['p_last4']==[]

def test_rule_management():
    r=dict(bank='Santander',origin='MexPago',concept='Employer Bill.com',enabled=False)
    settings=identification(dict(own_names=['Name','Name'],income_rules=[r]))
    assert settings['own_names']==['Name']
    assert not matches_income(r,'santander','mexpago','Employer Bill.com 123')
    assert matches_income(r|{'enabled':True},'santander','mexpago','Employer Bill.com 123')
    assert not matches_income(r|{'enabled':True},'santander','other','Employer Bill.com 123')
    with pytest.raises(ValueError): identification(dict(own_names=[],income_rules=[r|{'concept':''}]))

def test_opening_is_equity_not_income():
    l=Ledger([Account('bank','santander','asset',opening='1000'),Account('cash','cash','asset')],AT)
    l._post(Journal('@opening:cash','opening',NOW,(Entry('cash',money('1500')),Entry('@equity',credit=money('1500')))))
    s=l.summary()
    assert s['assets']==money('2500') and s['net_worth']==money('2500')
    assert s['income']==s['expenses']==s['cash_flow']==money('0')
    history=dashboard(l,NOW)
    assert history['opening_net_worth']=='1000.00' and history['history'][-1]['net_worth']=='2500.00'

def test_settings_api_scoped_and_validation():
    client=TestClient(app)
    assert client.get('/api/settings').status_code==401
    calls=[]
    class Fake:
        def snapshot(self): return snapshot()
        def rpc(self,name,**kw): calls.append((name,kw)); return {'accounts':[]}
    app.dependency_overrides[owner_store]=Fake
    try:
        assert client.get('/api/settings').status_code==200
        assert client.post('/api/settings/account',json=request()).status_code==200
        assert calls[-1][0]=='finance_settings_account' and 'p_owner' not in calls[-1][1]
        assert client.post('/api/settings/account',json=request()|{'owner':'another'}).status_code==422
        assert client.post('/api/settings/identification',json={'own_names':[],'income_rules':[]}).status_code==200
    finally: app.dependency_overrides.clear()

def test_archived_accounts_do_not_accept_new_transactions():
    from app.transaction_resolver import Resolver
    l=Ledger([Account('old','nu','asset',last4=('1234',),archived_at=NOW.isoformat()),Account('active','nu','asset',last4=('4321',))],AT)
    assert Resolver(l).account('nu','1234') is None
    assert Resolver(l).account('nu','4321')=='active'
    with pytest.raises(ValueError,match='Reactiva'): l.record('m','expense','10',NOW,source='old')
    assert l.summary()['balances']['old']==0

def test_new_account_cannot_receive_historical_post():
    l=Ledger([Account('new','cash','asset',opened_at=NOW.isoformat())],AT)
    with pytest.raises(ValueError,match='anterior'): l.record('m','expense','10',AT,source='new')
    l.record('m','expense','10',NOW,source='new')
    assert l.balance('new')==money('-10')
