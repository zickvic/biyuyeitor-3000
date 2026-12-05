from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock
import pytest
from app.gmail_import import prepare, run
from app.supabase_store import restore
from test_supabase_store import snapshot, persist, CFG

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)
OWNER = '00000000-0000-0000-0000-000000000001'

def context():
    return dict(snapshot=snapshot(), settings={'income_rules':CFG['income_rules'],'own_names':CFG['own_names']}, checkpoints=[])

def message(mid='real-test', date='04/12/2026', last4='0504'):
    return dict(message_id=mid,sender='Santander <santander@envio.santander.com.mx>',subject='Pago/Compra con Tarjeta Santander',body_text=f'Te informamos que se ha realizado una compra en el comercio COMERCIO PRUEBA con tu tarjeta de TDC terminación **{last4}, por un monto de $190.00 MXN. El {date} a las 19:03:44 hrs.')

def preview(c, msgs): return prepare(c,msgs,OWNER,NOW)

def test_purchase_and_replay():
    c=context(); p=preview(c,[message()]); assert p['new_journals']==1
    assert str(p['after']['net_worth'])=='61810.00'
    persist(c['snapshot'],p['changes']); p=preview(c,[message()]); assert p['writes']==0

def test_unknown_sender():
    m=message(); m['sender']='not-bank@example.invalid'; p=preview(context(),[m]); assert p['ignored']==1 and p['writes']==0

@pytest.mark.parametrize('msg,reason,status',[(message(date='30/11/2026'),'historical','historical'),(message(date='07/12/2026'),'future_operation','review'),(message(last4='9999'),'unresolved_accounts_or_classification','review')])
def test_review_and_history(msg,reason,status):
    p=preview(context(),[msg]); assert p['new_journals']==0 and p['changes'][0]['reason']==reason and p['changes'][0]['status']==status

def test_closed_period():
    c=context(); c['checkpoints']=[dict(account_id='santander_debit',through='2026-12-04')]; p=preview(c,[message()]); assert p['changes'][0]['reason']=='reconciled_period'

def test_distinct_duplicate_notifications():
    p=preview(context(),[message('a'),message('b')]); assert p['new_journals']==0 and all(e['reason']=='possible_duplicate_notification' for e in p['changes'])

def test_manual_duplicate():
    c=context(); s=c['snapshot']; s['journals'].append(dict(journal_id='manual:1',kind='expense',occurred_at='2026-12-04T19:03:00-06:00',description='Manual')); s['entries'] += [dict(journal_id='manual:1',line_no=1,account_id='@expense',debit='190.00',credit='0'),dict(journal_id='manual:1',line_no=2,account_id='santander_credit',debit='0',credit='190.00')]; assert preview(c,[message()])['changes'][0]['reason']=='possible_manual_duplicate'

def test_token_and_dry_run(monkeypatch):
    import app.gmail_import as mod
    original=mod.prepare
    monkeypatch.setattr(mod,'prepare',lambda c,m,o:original(c,m,o,NOW))
    store=Mock(owner=OWNER); store.rpc.return_value=context(); p=run(store,[message()]); assert store.rpc.call_count==1
    with pytest.raises(ValueError): run(store,[message()], 'wrong')
    assert store.rpc.call_count==2
    run(store,[message()],p['token']); assert store.rpc.call_args.args==('finance_apply_gmail',)

def test_context_changes_token():
    c=context(); p=preview(c,[message()]); c['settings']['own_names'].append('OTHER'); assert preview(c,[message()])['token']!=p['token']

def test_review_authentication():
    from fastapi.testclient import TestClient
    from app.web import app
    assert TestClient(app).get('/api/review').status_code==401

def test_review_only_pending():
    from fastapi.testclient import TestClient
    from app.web import app, owner_store
    store=Mock(); store.snapshot.return_value={'events':[dict(message_id='a',bank='santander',reason='parser_review',evidence={'reason':'unsupported_template'},status='review'),dict(message_id='b',status='posted')]}
    app.dependency_overrides[owner_store]=lambda:store
    try:
        r=TestClient(app).get('/api/review'); assert r.status_code==200 and [e['message_id'] for e in r.json()['items']]==['a']
    finally: app.dependency_overrides.pop(owner_store,None)
