from copy import deepcopy
import json
from pathlib import Path
from fastapi.testclient import TestClient
from app.web import app, owner_store
from app.financial_setup import prepare
from app.transaction_resolver import Resolver
from app.ledger import Ledger, Account

class FakeStore:
    def __init__(self): self.profile=None; self.calls=[]
    def snapshot(self): return {'profile':self.profile}
    def rpc(self,name,**kwargs): self.calls.append((name,kwargs)); self.profile={'initialized':True}

def config(): return json.loads(Path('examples/financial_setup.json').read_text())

def test_auth_required():
    assert TestClient(app).get('/api/status').status_code==401

def test_setup_flow():
    store=FakeStore(); app.dependency_overrides[owner_store]=lambda:store
    try:
        c=TestClient(app); cfg=config()
        assert c.get('/api/status').json()=={'initialized':False}
        p=c.post('/api/setup/preview',json=cfg); assert p.status_code==200; assert p.json()['summary']['net_worth']=='62000.00'; assert not store.calls
        assert c.post('/api/setup/initialize',json={'setup':cfg}).status_code==422
        assert c.post('/api/setup/initialize',json={'setup':cfg,'confirm':'INITIALIZE'}).status_code==200
        assert len(store.calls)==1
        assert c.post('/api/setup/initialize',json={'setup':cfg,'confirm':'INITIALIZE'}).status_code==409
    finally: app.dependency_overrides.clear()

def test_multiple_cards_share_payment_account():
    cfg=config(); first=next(a for a in cfg['accounts'] if a['id']=='santander_credit'); second=deepcopy(first); second.update(id='santander_credit_two',name='Second card',last4=['9999'],opening='1000.00'); cfg['accounts'].append(second)
    normalized,summary=prepare(cfg); assert str(summary['debt'])=='16000.00'
    ledger=Ledger([Account(**a) for a in normalized['accounts']],normalized['activated_at']); r=Resolver(ledger)
    assert r.account('santander','9999','liability')=='santander_credit_two'
    assert r.account('santander',None,'liability') is None
    ledger.record('payment','card_payment','100',normalized['activated_at'],source='santander_debit',destination='santander_credit_two')
    assert str(ledger.balance('santander_credit_two'))=='900.00'; assert str(ledger.balance('santander_credit'))=='15000.00'

def test_token_owner_not_cli_owner(monkeypatch):
    from app import web
    from uuid import uuid4
    uid,cli,other=map(str,(uuid4(),uuid4(),uuid4()))
    for k,v in {'SUPABASE_URL':'https://example.supabase.co','SUPABASE_SECRET_KEY':'sb_secret_fake','SUPABASE_PUBLISHABLE_KEY':'sb_publishable_fake','WEB_ALLOWED_USER_IDS':uid,'SUPABASE_USER_ID':cli}.items(): monkeypatch.setenv(k,v)
    class Response:
        status_code=200
        def json(self): return {'id':uid}
    response=Response()
    monkeypatch.setattr(web.requests,'get',lambda *a,**kw:response)
    assert web.owner_store('Bearer fake').owner==uid
    response.json=lambda:{'id':other}
    assert TestClient(app).get('/api/status',headers={'Authorization':'Bearer fake'}).status_code==403
    response.status_code=401
    assert TestClient(app).get('/api/status',headers={'Authorization':'Bearer fake'}).status_code==401
