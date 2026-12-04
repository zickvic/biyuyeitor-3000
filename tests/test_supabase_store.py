import json
from pathlib import Path
from unittest.mock import Mock
import pytest
from app.bank_parsers import parse_message
from app.ledger import Account, Ledger
from app.supabase_store import Store, plan, restore

CFG=json.loads(Path('examples/ledger_accounts.json').read_text())
ROWS=[parse_message(m) for m in json.loads(Path('examples/bank_messages.json').read_text())]

def snapshot():
    l=Ledger([Account(**a) for a in CFG['accounts']],CFG['activated_at'])
    s=dict(profile={'activated_at':CFG['activated_at']},accounts=[dict(account_id=a.id,institution=a.institution,kind=a.kind,last4=list(a.last4),payment_account=a.payment_account) for a in l.accounts.values()],journals=[],entries=[],events=[],references=[])
    for j in l.journals.values():
        s['journals'].append(dict(journal_id=j.id,kind=j.kind,occurred_at=j.at.isoformat(),description=j.description))
        for i,e in enumerate(j.entries,1): s['entries'].append(dict(journal_id=j.id,line_no=i,account_id=e.account,debit=str(e.debit),credit=str(e.credit)))
    return s

def run(s,rows): return plan(s,rows,CFG['income_rules'],CFG['own_names'])

def persist(s,events):
    for e in events:
        if e['status']=='posted':
            j=e['journal']; jid=j['id']
            if not any(x['journal_id']==jid for x in s['journals']):
                s['journals'].append(dict(journal_id=jid,kind=j['kind'],occurred_at=j['at'],description=j['description']))
                s['entries'] += [dict(journal_id=jid,line_no=1,account_id=j['debit'],debit=j['amount'],credit='0'),dict(journal_id=jid,line_no=2,account_id=j['credit'],debit='0',credit=j['amount'])]
            if e['reference']: s['references'].append(dict(bank=e['bank'],operation_kind=e['operation_kind'],reference=e['reference'],journal_id=jid))
        s['events']=[x for x in s['events'] if x['message_id']!=e['message_id']]+[e]

def test_restore_opening(): assert str(restore(snapshot()).ledger.summary()['net_worth'])=='62000.00'
def test_plan_and_replay():
    s=snapshot(); events,results,summary=run(s,ROWS)
    assert len(events)==7 and str(summary['net_worth'])=='79273.18'
    persist(s,events)
    assert run(s,ROWS)[0]==[]
    assert run(s,ROWS)[2]==summary

def test_late_receipt():
    s=snapshot(); events,_,_=run(s,[ROWS[2]]); persist(s,events)
    events,_,_=run(s,[ROWS[1]])
    assert events[0]['journal']['id']=='email:example-3'

def test_pending_survives():
    s=snapshot(); events,_,_=run(s,[ROWS[1]]); persist(s,events)
    assert run(s,[])[0]==[]
    events,_,_=run(s,[ROWS[2]])
    assert len(events)==2 and all(e['status']=='posted' for e in events)

def test_rpc_headers():
    session=Mock(); session.post.return_value.status_code=200; session.post.return_value.content=b'{}'; session.post.return_value.json.return_value={}
    store=Store('https://example.supabase.co','sb_secret_fake','00000000-0000-0000-0000-000000000001',session)
    store.snapshot(); kwargs=session.post.call_args.kwargs
    assert kwargs['headers']['apikey']=='sb_secret_fake' and 'Authorization' not in kwargs['headers'] and kwargs['allow_redirects'] is False

def test_bad_url():
    with pytest.raises(ValueError): Store('https://example.com','sb_secret_fake','00000000-0000-0000-0000-000000000001')

def test_no_empty_write():
    session=Mock(); s=Store('https://example.supabase.co','sb_secret_fake','00000000-0000-0000-0000-000000000001',session); s.apply({},[]); session.post.assert_not_called()
