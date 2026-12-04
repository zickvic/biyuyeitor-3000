import json
from pathlib import Path
from decimal import Decimal as D
import pytest
from app.ledger import Account, Ledger
from app.transaction_resolver import Resolver
from app.bank_parsers import parse_message

AT='2026-12-01T00:00:00-06:00'
NOW='2026-12-03T19:37:00-06:00'

def setup():
    cfg=json.loads(Path('examples/ledger_accounts.json').read_text())
    l=Ledger([Account(**a) for a in cfg['accounts']],AT)
    r=Resolver(l,cfg['income_rules'],cfg['own_names'])
    rows=[parse_message(m) for m in json.loads(Path('examples/bank_messages.json').read_text())]
    return l,r,rows

def test_opening():
    l,_,_=setup(); s=l.summary()
    assert s['net_worth']==D('62000') and s['income']==s['expenses']==s['cash_flow']==0

@pytest.mark.parametrize('kind,src,dst,net,cash',[
 ('expense','santander_credit',None,-100,0),('expense','cash',None,-100,-100),
 ('expense','nu_debit',None,-100,-100),('income',None,'nu_debit',100,100),
 ('yield',None,'nu_debit',100,100),('transfer','nu_debit','mp',0,0),
 ('card_payment','santander_debit','santander_credit',0,-100),
 ('card_payment','nu_debit','nu_credit',0,-100)])
def test_movements(kind,src,dst,net,cash):
    l,_,_=setup(); l.record('manual',kind,'100',NOW,src,dst)
    assert l.summary()['net_worth']==62000+net and l.summary()['cash_flow']==cash
    assert all(sum(e.debit-e.credit for e in j.entries)==0 for j in l.journals.values())

@pytest.mark.parametrize('amount',['0','-1','1.001','NaN','Infinity'])
def test_invalid_amount(amount):
    l,_,_=setup()
    with pytest.raises(ValueError): l.record('m','expense',amount,NOW,'cash')

def test_historical():
    l,_,_=setup()
    with pytest.raises(ValueError): l.record('m','expense','1','2026-11-01T00:00:00-06:00','cash')

def test_idempotency():
    l,_,_=setup(); l.record('m','expense','1',NOW,'cash'); l.record('m','expense','1',NOW,'cash')
    assert l.balance('cash')==1999
    with pytest.raises(ValueError): l.record('m','expense','2',NOW,'cash')

def test_demo():
    l,r,rows=setup(); out=r.resolve(rows)
    assert [x['status'] for x in out]==['posted','posted','posted','review','review','posted','posted']
    assert out[1]['journal_id']==out[2]['journal_id']
    assert l.summary()['expenses']==D('233.82') and l.summary()['income']==D('17507')
    before=l.summary(); r.resolve(rows); assert l.summary()==before

def test_late_receipt():
    l,r,rows=setup(); r.resolve([rows[2]]); before=l.summary(); r.resolve([rows[1]])
    assert l.summary()==before and l.sources['example-2']==l.sources['example-3']

def test_receipt_first():
    l,r,rows=setup(); assert r.resolve([rows[1]])[0]['status']=='review'; r.resolve([rows[2]])
    assert l.sources['example-2']==l.sources['example-3']

def test_confirm_estimated_payment():
    l,r,rows=setup(); r.resolve([rows[3]])
    with pytest.raises(ValueError): r.confirm('example-4','card_payment','santander_debit','santander_credit')
    r.confirm('example-4','card_payment','santander_debit','santander_credit',NOW)
    assert l.balance('santander_credit')==D('165.72') and l.summary()['net_worth']==62000

def test_manual_link():
    l,r,rows=setup(); l.record('m','expense','114',rows[0]['transaction']['occurred_at'],'santander_credit')
    assert r.resolve([rows[0]])[0]['reason']=='possible_manual_duplicate'
    r.confirm('example-1','expense',existing_journal='m'); assert l.summary()['expenses']==114

def test_unknown_receipt():
    l,r,rows=setup(); assert r.resolve([rows[1]])[0]['status']=='review'

def test_missing_account():
    l,r,rows=setup(); rows[0]['transaction']['source_last4']='9999'; assert r.resolve([rows[0]])[0]['status']=='review'

def test_reference_replay():
    l,r,rows=setup(); r.resolve([rows[6]]); before=l.summary(); copy=dict(rows[6],message_id='repeat')
    r.resolve([copy]); assert l.summary()==before and l.sources['repeat']==l.sources['example-7']
