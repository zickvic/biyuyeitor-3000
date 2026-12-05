from datetime import datetime
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from app.ledger import Account, Ledger
from app.manual_transactions import prepare_manual
from app.web import app

@pytest.fixture
def ledger():
    return Ledger([Account('a','santander','asset',opening='1000'),Account('b','nu','asset'),Account('c','santander','liability',payment_account='a')],'2026-12-01T00:00:00-06:00')

def payload(**kw):
    return dict(dict(request_id=str(uuid4()),kind='expense',amount='100.00',at='2026-12-02T10:00',source='c',destination=None,description='Compra'),**kw)

NOW=datetime.fromisoformat('2026-12-04T18:00:00-06:00')

@pytest.mark.parametrize('kind,src,dst,net',[('expense','c',None,'900'),('expense','a',None,'900'),('income',None,'a','1100'),('transfer','a','b','1000'),('card_payment','a','c','1000')])
def test_posting(ledger,kind,src,dst,net):
    p=payload(kind=kind,source=src,destination=dst)
    result=prepare_manual(p,ledger,NOW)
    assert ledger.summary()['net_worth']==int(net)
    assert prepare_manual(p,ledger,NOW)==result
    assert len(ledger.journals)==2

@pytest.mark.parametrize('kw',[{'amount':'0'},{'amount':'1.001'},{'amount':'1000000000000'},{'at':'2026-12-05T10:00'},{'at':'2026-11-30T10:00'},{'source':'bad'},{'kind':'transfer','source':'a','destination':'a'},{'kind':'card_payment','source':'b','destination':'c'},{'description':''},{'destination':'a'}])
def test_invalid(ledger,kw):
    with pytest.raises(ValueError): prepare_manual(payload(**kw),ledger,NOW)
    assert len(ledger.journals)==1

def test_auth():
    assert TestClient(app).post('/api/transactions/manual',json=payload()).status_code==401
