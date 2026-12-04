from datetime import date
import pytest
from app.billing_cycles import prepare_statement,next_cycle,summarize_statement,summarize_obligations
from app.web import app,owner_store
from fastapi.testclient import TestClient

def payload(): return dict(account_id='first_card',cutoff_date='2026-12-01',due_date='2026-12-23',statement_balance='5000.00',interest_free_payment='4000.00')

@pytest.mark.parametrize('change',[{'cutoff_date':'2026-12-05'},{'due_date':'2026-11-30'},{'interest_free_payment':'5001'},{'statement_balance':'1.001'},{'interest_free_payment':200},{'interest_free_payment':'-1'}])
def test_invalid(change):
    with pytest.raises(ValueError): prepare_statement(payload()|change,date(2026,12,4))

def test_valid(): assert prepare_statement(payload(),date(2026,12,4))['p_interest_free']=='4000.00'

def test_month_end():
    assert next_cycle('2026-01-31','2026-02-20',date(2026,2,1))=={'cutoff_date':'2026-02-28','due_date':'2026-03-20'}
    assert next_cycle('2026-01-31','2026-02-20',date(2026,3,1))['cutoff_date']=='2026-03-31'

def test_payment():
    row=payload()|dict(paid_observed='4500',paid_by_due='1000',coverage_complete=True)
    result=summarize_statement(row,date(2026,12,24))
    assert result['interest_free_remaining']=='0.00' and result['overdue'] is True
    assert summarize_statement(row|{'coverage_complete':False},date(2026,12,24))['interest_free_remaining'] is None

def test_api():
    assert TestClient(app).get('/api/billing').status_code==401
    class Fake:
        def rpc(self,name,**kw):
            if name=='finance_cards': return []
            if name=='finance_billing_cycles': return []
            assert name=='finance_save_statement' and kw['p_account']=='first_card'
    app.dependency_overrides[owner_store]=Fake
    try:
        c=TestClient(app)
        assert c.get('/api/billing').json()['statements']==[]
        p=payload()|{'cutoff_date':'2020-01-01','due_date':'2020-01-23'}
        assert c.post('/api/billing',json=p).json()=={'saved':True}
        assert c.post('/api/billing',json=p|{'interest_free_payment':'-1'}).status_code==422
    finally: app.dependency_overrides.clear()


def test_obligations():
    cards=[{'id':'a'},{'id':'b'},{'id':'c'}]
    statements=[{'account_id':'a','interest_free_remaining':'2500.00'},{'account_id':'b','interest_free_remaining':None}]
    assert summarize_obligations(cards,statements)=={'known_remaining':'2500.00','unknown_card_ids':['b','c'],'complete':False}
    assert summarize_obligations(cards[:1],statements[:1])['complete'] is True

def test_no_minimum_field():
    assert 'p_minimum' not in prepare_statement(payload(),date(2026,12,4))
    with pytest.raises(ValueError): prepare_statement(payload()|{'minimum_payment':'10'},date(2026,12,4))
