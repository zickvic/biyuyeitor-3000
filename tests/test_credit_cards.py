import pytest
from app.credit_cards import prepare_card
from app.web import app,owner_store
from fastapi.testclient import TestClient

def payload(): return dict(id='second_card',name='Second card',credit_limit='20000.00',cutoff_date='2026-12-15',due_date='2027-01-05',payment_account='santander_debit',last4=['9999'],create=True)

@pytest.mark.parametrize('change',[{'credit_limit':'1.001'},{'credit_limit':'0'},{'last4':['9999','9999']},{'last4':[]},{'due_date':'2026-12-01'},{'opening':'100'},{'create':'true'}])
def test_invalid(change):
    with pytest.raises(ValueError): prepare_card(payload()|change)

def test_valid():
    assert prepare_card(payload())['p_limit']=='20000.00'

def test_api():
    assert TestClient(app).get('/api/cards').status_code==401
    class Store:
        def rpc(self,name,**kw):
            if name=='finance_cards': return []
            assert name=='finance_save_card' and kw['p_payment']=='santander_debit'
    app.dependency_overrides[owner_store]=Store
    try:
        c=TestClient(app)
        assert c.get('/api/cards').json()==[]
        assert c.post('/api/cards',json=payload()).json()=={'saved':True}
        assert c.post('/api/cards',json=payload()|{'opening':'1'}).status_code==422
    finally: app.dependency_overrides.clear()
