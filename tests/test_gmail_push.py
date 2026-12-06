import base64,json
from contextlib import closing
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from app import gmail_push as p, gmail_sync as sync
from app.web import app

@pytest.fixture
def cfg(tmp_path,monkeypatch):
    monkeypatch.setattr(p,'DB',tmp_path/'push.sqlite3')
    for k,v in dict(GMAIL_PUSH_ENABLED='1',GMAIL_SYNC_ENABLED='1',GMAIL_PUSH_TOPIC='projects/test/topics/gmail',GMAIL_PUSH_SUBSCRIPTION='projects/test/subscriptions/push',GMAIL_PUSH_AUDIENCE='https://example.com/api/webhooks/gmail',GMAIL_PUSH_SERVICE_ACCOUNT='push@example.iam.gserviceaccount.com',GMAIL_ACCOUNT='mail@example.com').items(): monkeypatch.setenv(k,v)
    monkeypatch.setattr(p,'verify',lambda token,audience:{'email':'push@example.iam.gserviceaccount.com','email_verified':True})
    return TestClient(app)

def body(email='mail@example.com',subscription='projects/test/subscriptions/push'):
    return {'subscription':subscription,'message':{'data':base64.b64encode(json.dumps({'emailAddress':email,'historyId':'123'}).encode()).decode()}}

def post(c,b=None): return c.post('/api/webhooks/gmail',json=b or body(),headers={'Authorization':'Bearer signed'})

def test_auth_required(cfg):
    assert cfg.post('/api/webhooks/gmail',json=body()).status_code==401
    assert not p.DB.exists()

def test_wrong_identity(cfg,monkeypatch):
    monkeypatch.setattr(p,'verify',lambda *a:{'email':'wrong','email_verified':True})
    assert post(cfg).status_code==403
    assert not p.DB.exists()

def test_wrong_mailbox_subscription(cfg):
    assert post(cfg,body(email='wrong')).status_code==400
    assert post(cfg,body(subscription='wrong')).status_code==400
    assert not p.DB.exists()

def test_invalid_signature(cfg,monkeypatch):
    def bad(*a): raise ValueError()
    monkeypatch.setattr(p,'verify',bad)
    assert post(cfg).status_code==401

def test_disabled(cfg,monkeypatch):
    monkeypatch.setenv('GMAIL_PUSH_ENABLED','0')
    assert post(cfg).status_code==503

def test_durable_coalescing(cfg,monkeypatch):
    assert post(cfg).status_code==204
    assert post(cfg).status_code==204
    monkeypatch.setattr(sync,'target_from_env',lambda *a:object())
    run=Mock(return_value={'remaining':0}); monkeypatch.setattr(sync,'execute',run)
    assert p.health()['pending']
    p.drain(); assert not p.health()['pending']
    assert p.drain()=={'state':'idle'}; assert run.call_count==1

def test_failure_keeps_event(cfg,monkeypatch):
    post(cfg); monkeypatch.setattr(sync,'target_from_env',lambda *a:object())
    run=Mock(side_effect=sync.SyncError('already_running')); monkeypatch.setattr(sync,'execute',run)
    with pytest.raises(sync.SyncError): p.drain()
    assert p.health()['pending']

def test_event_during_import_not_lost(cfg,monkeypatch):
    post(cfg); monkeypatch.setattr(sync,'target_from_env',lambda *a:object())
    def run(*a,**k):
        post(cfg); return {'remaining':0}
    monkeypatch.setattr(sync,'execute',run); p.drain(); assert p.health()['pending']

def test_backlog_retained(cfg,monkeypatch):
    post(cfg); monkeypatch.setattr(sync,'target_from_env',lambda *a:object())
    monkeypatch.setattr(sync,'execute',lambda *a,**k:{'remaining':1}); p.drain(); assert p.health()['pending']

def test_renew(cfg,monkeypatch,tmp_path):
    monkeypatch.setattr(sync,'STATUS_PATH',tmp_path/'status.json')
    svc=Mock(); svc.users().watch().execute.return_value={'expiration':'4102444800000','historyId':'1'}
    monkeypatch.setattr(p,'connect',lambda **k:svc)
    assert p.renew()['state']=='watch_registered'
    assert p.health()['state']=='active' and p.health()['pending']

def test_four_hour_threshold(cfg,monkeypatch,tmp_path):
    from datetime import datetime,timezone,timedelta
    from uuid import uuid4
    owner=str(uuid4()); monkeypatch.setenv('GMAIL_IMPORT_USER_ID',owner)
    path=tmp_path/'status.json'; now=datetime.now(timezone.utc)
    sync.write_status(dict(owner=owner,project='p',state='success',last_attempt=now.isoformat()),path)
    assert sync.public_status(owner,'p',path,now+timedelta(hours=4))['state']=='success'
    assert sync.public_status(owner,'p',path,now+timedelta(hours=5))['state']=='stale'
