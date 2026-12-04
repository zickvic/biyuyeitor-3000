import pytest
from fastapi.testclient import TestClient
from app.web import app, owner_store
from app.supabase_store import RPCError

PAYLOAD={'account_id':'nu','effective':'2026-12-04','basis':365,'tiers':[{'cap':'25000','annual_percent':'13'}]}

class Fake:
    def __init__(self): self.calls=[]; self.failure=None
    def rpc(self,name,**kw):
        self.calls.append((name,kw))
        if self.failure: raise self.failure

@pytest.fixture
def client():
    store=Fake(); app.dependency_overrides[owner_store]=lambda:store
    try: yield TestClient(app),store
    finally: app.dependency_overrides.pop(owner_store,None)

def test_explicit_correction(client):
    c,s=client
    assert c.post('/api/yields/correct',json=PAYLOAD).status_code==200
    assert s.calls==[('finance_correct_yield_rate',dict(p_account='nu',p_effective='2026-12-04',p_basis=365,p_tiers=[{'cap':'25000.00','annual_percent':'13'}]))]

def test_create_stays_create(client):
    c,s=client
    assert c.post('/api/yields',json=PAYLOAD).status_code==200
    assert s.calls[0][0]=='finance_save_yield_rate'

@pytest.mark.parametrize('code,status,expected',[('23505',409,409),('P0002',400,404),('P0001',400,422),('PGRST202',404,503),(None,500,503)])
def test_errors(client,code,status,expected):
    c,s=client; s.failure=RPCError('test',status,code)
    assert c.post('/api/yields/correct',json=PAYLOAD).status_code==expected

def test_invalid(client):
    c,s=client
    assert c.post('/api/yields/correct',json=dict(PAYLOAD,tiers=[])).status_code==422
    assert not s.calls

def test_auth():
    assert TestClient(app).post('/api/yields/correct',json=PAYLOAD).status_code==401
