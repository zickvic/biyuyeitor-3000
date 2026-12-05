from datetime import datetime
import pytest
from fastapi.testclient import TestClient
from app.ledger import Account, Ledger
from app.transactions import transactions
from app.web import app

@pytest.fixture
def ledger():
    l=Ledger([Account('a','santander','asset',opening='1000'),Account('b','nu','asset'),Account('c','santander','liability',opening='100')],'2026-12-01T00:00:00-06:00')
    l.record('t','transfer','200','2026-12-02T10:00:00-06:00',source='a',destination='b')
    l.record('p','card_payment','50','2026-12-03T10:00:00-06:00',source='a',destination='c')
    l.record('e','expense','25','2026-12-04T02:00:00+00:00',source='c',description='Café')
    l.record('i','income','100','2026-12-04T12:00:00-06:00',destination='a')
    l.record('future','yield','1','2026-12-05T12:00:00-06:00',destination='b')
    return l

NOW=datetime.fromisoformat('2026-12-04T18:00:00-06:00')

def test_order_and_direction(ledger):
    r=transactions(ledger,now=NOW)
    assert [x['id'] for x in r['items']]==['i','e','p','t']
    assert r['items'][-1]['source']==['a'] and r['items'][-1]['destination']==['b']
    assert r['items'][-1]['net_change']=='0.00'
    assert r['items'][1]['net_change']=='-25.00'

def test_filters(ledger):
    assert transactions(ledger,query='CAFE',now=NOW)['total']==1
    assert transactions(ledger,account='a',now=NOW)['total']==3
    assert transactions(ledger,kind='card_payment',now=NOW)['total']==1
    assert transactions(ledger,start='2026-12-03',end='2026-12-03',now=NOW)['total']==2

def test_pagination_read_only(ledger):
    before=ledger.summary()
    r=transactions(ledger,page=2,limit=2,now=NOW)
    assert r['total']==4 and [x['id'] for x in r['items']]==['p','t']
    assert ledger.summary()==before

@pytest.mark.parametrize('kwargs',[{'page':0},{'limit':101},{'kind':'opening'},{'account':'unknown'},{'start':'bad'},{'start':'2026-12-04','end':'2026-12-01'}])
def test_invalid(ledger,kwargs):
    with pytest.raises(ValueError): transactions(ledger,now=NOW,**kwargs)

def test_auth():
    assert TestClient(app).get('/api/transactions').status_code==401
