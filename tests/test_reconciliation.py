from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import Mock
import pytest
from app.reconciliation import command,context_view
from app.gmail_import import digest,prepare
from app.supabase_store import restore,plan
from app.transactions import transactions
from app.dashboard import dashboard
from app.categories import classification_map
from test_supabase_store import snapshot,persist,ROWS,CFG
from test_gmail_import import context,message,NOW,OWNER


def add(s,jid,kind,amount,debit,credit,at='2026-12-04T18:00:00-06:00'):
    s['journals'].append(dict(journal_id=jid,kind=kind,occurred_at=at,description=jid))
    s['entries'] += [dict(journal_id=jid,line_no=1,account_id=debit,debit=amount,credit='0'),dict(journal_id=jid,line_no=2,account_id=credit,debit='0',credit=amount)]


def payload(s,action,**kw):
    return dict(action=action,token=digest(s),request_id=str(uuid4()),reason='Prueba',confirm=True,**kw)


def test_balance_match_and_explicit_adjustment():
    s=snapshot(); bal=restore(s).ledger.balance('cash'); p=payload(s,'balance',account_id='cash',reported_balance=str(bal))
    assert command(p,s,NOW)['p_command']['adjust'] is False
    p['reported_balance']='1900.00'
    with pytest.raises(ValueError): command(p,s,NOW)
    p['adjust']=True
    assert command(p,s,NOW)['p_command']['expected_balance']==str(bal)


def test_stale_and_confirmation():
    s=snapshot(); p=payload(s,'balance',account_id='cash',reported_balance='2000.00');p['token']='old'
    with pytest.raises(RuntimeError): command(p,s,NOW)
    p['token']=digest(s);p['confirm']=False
    with pytest.raises(ValueError): command(p,s,NOW)


def corrected_snapshot(cancel=False):
    s=snapshot(); add(s,'manual:old','expense','350.00','@expense','cash'); add(s,'reversal:old','reversal','350.00','cash','@expense')
    if not cancel: add(s,'correction:new','expense','150.00','@expense','cash')
    s['corrections']=[dict(original='manual:old',reversal='reversal:old',replacement=None if cancel else 'correction:new')]
    return s


@pytest.mark.parametrize('cancel,expense',[(False,'150.00'),(True,'0.00')])
def test_effective_correction(cancel,expense):
    s=corrected_snapshot(cancel); l=restore(s).ledger
    assert str(l.summary()['expenses'])==expense
    assert l.summary()['net_worth']==restore(snapshot()).ledger.summary()['net_worth']-l.summary()['expenses']
    rows=transactions(l,now=NOW,classifications={})
    assert rows['total']==(0 if cancel else 1)
    assert len(dashboard(l,NOW)['activity'])==(0 if cancel else 1)
    assert not any(j.id.startswith(('manual:old','reversal:')) for j in l.journals.values())


def test_correction_chain():
    s=corrected_snapshot();add(s,'reversal:new','reversal','150.00','cash','@expense');s['corrections'].append(dict(original='correction:new',reversal='reversal:new',replacement=None))
    assert restore(s).ledger.summary()==restore(snapshot()).ledger.summary()


def test_adjustment_not_income_or_expense():
    s=snapshot();add(s,'adjustment:a','adjustment','10.00','cash','@equity');l=restore(s).ledger
    assert str(l.summary()['expenses'])=='0.00' and str(l.summary()['income'])=='0.00'
    assert transactions(l,kind='adjustment',now=NOW,classifications={})['breakdown']==[]
    assert transactions(l,kind='adjustment',now=NOW)['total']==1


def test_correct_command_and_cancel():
    s=snapshot();add(s,'manual:old','expense','350.00','@expense','cash')
    p=payload(s,'correct',journal_id='manual:old',kind='expense',amount='150.00',at='2026-12-04T18:00:00',source='cash',destination=None,description='Corrected')
    assert command(p,s,NOW)['p_command']['journal']['amount']=='150.00'
    p['kind']='income';p['source']=None;p['destination']='cash'
    with pytest.raises(ValueError): command(p,s,NOW)
    assert command(payload(s,'cancel',journal_id='manual:old'),s,NOW)['p_command']['action']=='cancel'
    with pytest.raises(ValueError): command(payload(corrected_snapshot(),'cancel',journal_id='manual:old'),corrected_snapshot(),NOW)


def test_discarded_and_historical_terminal():
    c=context();s=c['snapshot']; p=prepare(c,[message()],OWNER,NOW); e=deepcopy(p['changes'][0]);e.update(status='discarded',reason='user',journal_id=None);s['events'].append(e)
    p=prepare(c,[message()],OWNER,NOW); assert p['writes']==0 and p['new_journals']==0 and p['results'][0]['status']=='discarded'


def test_imported_canceled_never_reposts():
    c=context();s=c['snapshot']; p=prepare(c,[message()],OWNER,NOW);persist(s,p['changes']);jid=p['changes'][0]['journal_id'];at=p['changes'][0]['journal']['at'];add(s,'reversal:email','reversal','190.00','santander_credit','@expense',at)
    s['corrections']=[dict(original=jid,reversal='reversal:email',replacement=None)]
    p=prepare(c,[message()],OWNER,NOW);assert p['writes']==0 and p['new_journals']==0 and p['after']==restore(snapshot()).ledger.summary()


def test_review_link_amount_and_kind():
    c=context();s=c['snapshot'];e=prepare(c,[message()],OWNER,NOW)['changes'][0];e.update(status='review',reason='possible_manual_duplicate',journal_id=None);s['events'].append(e)
    add(s,'manual:match','expense','190.00','@expense','santander_credit')
    p=payload(s,'link',message_id=e['message_id'],journal_id='manual:match');assert command(p,s,NOW)['p_command']['journal_id']=='manual:match'
    add(s,'manual:bad','income','190.00','cash','@income');p['journal_id']='manual:bad';p['token']=digest(s)
    with pytest.raises(ValueError):command(p,s,NOW)
    assert command(payload(s,'discard',message_id=e['message_id']),s,NOW)['p_command']['action']=='discard'


def test_authentication():
    from app.web import app
    from fastapi.testclient import TestClient
    c=TestClient(app);assert c.get('/api/reconciliation').status_code==401;assert c.post('/api/reconciliation',json={}).status_code==401
