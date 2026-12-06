from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock
import pytest
from app.document_reconciliation import preview, prepare_confirmation
from app.statement_import import executable, PDFProcessingError, read_pdf
from app.gmail_import import prepare
from test_supabase_store import snapshot
from test_gmail_import import context, message, OWNER, NOW

CARD='santander_credit'

def row(**kw):
    return dict(date='2026-12-04',posted_date='2026-12-05',description='Uber',amount='190.00',kind='expense',**{}) | kw


def post(s,jid='manual:one',amount='190.00',desc='Uber',day='2026-12-04',account=CARD):
    s['journals'].append(dict(journal_id=jid,kind='expense',occurred_at=day+'T19:00:00-06:00',description=desc))
    s['entries'] += [dict(journal_id=jid,line_no=1,account_id='@expense',debit=amount,credit='0'),dict(journal_id=jid,line_no=2,account_id=account,debit='0',credit=amount)]


def check(s,rows,h=None): return preview(s,h or [],CARD,rows,NOW)

def payload(p,rows,selections): return dict(account=CARD,rows=rows,token=p['token'],confirm=True,selections=selections)

def action(m,act='import',jid=None): return dict(row_key=m['row_key'],action=act,journal_id=jid)


def test_missing_and_historical_and_activation():
    s=snapshot(); rows=[row(),row(date='2026-11-30'),row(date='2026-12-01'),row(date='2026-12-07'),row(kind='card_payment'),row(kind='credit_review')]
    p=check(s,rows); assert [m['status'] for m in p['matches']]==['missing','historical','review','review','review','review']
    a=prepare_confirmation(payload(p,rows,[action(p['matches'][0])]),s,[],NOW)['p_actions'][0]
    assert a['journal_id'].startswith('statement:') and a['at']=='2026-12-04T00:00:00-06:00'
    for m in p['matches'][1:]:
        with pytest.raises(ValueError): prepare_confirmation(payload(p,rows,[action(m)]),s,[],NOW)


def test_exact_link_one_to_one_and_discrepancy():
    s=snapshot();post(s); rows=[row(description='UBR* PENDING.UBER.COM')];p=check(s,rows);m=p['matches'][0];assert m['status']=='candidate'
    assert prepare_confirmation(payload(p,rows,[action(m,'link','manual:one')]),s,[],NOW)['p_actions'][0]['action']=='link'
    rows=[row(amount='200',description='UBR* PENDING.UBER.COM')];p=check(s,rows);m=p['matches'][0]; assert m['status']=='discrepancy'
    with pytest.raises(ValueError):prepare_confirmation(payload(p,rows,[action(m,'link','manual:one')]),s,[],NOW)
    assert prepare_confirmation(payload(p,rows,[action(m,'correct','manual:one')]),s,[],NOW)['p_actions'][0]['row']['amount']=='200.00'
    rows=[row(),row()];p=check(s,rows);m,n=p['matches'];assert m['status']==n['status']=='ambiguous' and m['row_key']!=n['row_key']
    with pytest.raises(ValueError):prepare_confirmation(payload(p,rows,[action(m,'link','manual:one'),action(n,'link','manual:one')]),s,[],NOW)
    assert len(prepare_confirmation(payload(p,rows,[action(m,'link','manual:one'),action(n,'import_distinct')]),s,[],NOW)['p_actions'])==2


def test_scope_and_reupload_after_import():
    s=snapshot();post(s,account='nu_credit');rows=[row()];p=check(s,rows);m=p['matches'][0];assert m['status']=='missing'
    jid='statement:'+m['row_key'];post(s,jid=jid);history=[dict(account_id=CARD,row_key=m['row_key'],journal_id=jid,row_data=m['row'],action='import')]
    p2=check(s,rows,history);assert p2['matches'][0]['status']=='linked' and not p2['matches'][0]['eligible']
    with pytest.raises(RuntimeError):prepare_confirmation(payload(p,rows,[action(m)]),s,history,NOW)
    with pytest.raises(ValueError):prepare_confirmation(payload(p2,rows,[action(p2['matches'][0])]),s,history,NOW)
    # A modified merchant name cannot cause an existing document-linked candidate to be auto-imported.
    assert check(s,[row(description='UBER RIDE')],history)['matches'][0]['status']=='review'


def test_cancelled_purchase_not_auto_imported():
    s=snapshot();post(s);s['corrections']=[dict(original='manual:one',reversal='reverse:one',replacement=None)]
    m=check(s,[row()])['matches'][0];assert m['status']=='review' and not m['allow_distinct']


def test_stale_and_explicit_confirmation():
    s=snapshot();rows=[row()];p=check(s,rows);p2=payload(p,rows,[action(p['matches'][0])]);p2['confirm']=False
    with pytest.raises(ValueError):prepare_confirmation(p2,s,[],NOW)
    p2['confirm']=True;p2['rows']=[row(amount='191')]
    with pytest.raises(RuntimeError):prepare_confirmation(p2,s,[],NOW)


def test_future_email_after_document():
    c=context();s=c['snapshot'];post(s,jid='statement:one',desc='COMERCIO PRUEBA');p=prepare(c,[message()],OWNER,NOW)
    assert p['new_journals']==0 and p['changes'][0]['reason']=='possible_statement_duplicate'


def test_future_email_after_document_link_even_when_cancelled():
    c=context();s=c['snapshot'];post(s,desc='COMERCIO PRUEBA');s['corrections']=[dict(original='manual:one',reversal='reverse:one',replacement=None)]
    c['statement_history']=[dict(account_id=CARD,row_key='1',journal_id='manual:one',row_data=row(description='COMERCIO PRUEBA'))]
    p=prepare(c,[message()],OWNER,NOW);assert p['new_journals']==0 and p['changes'][0]['reason']=='possible_statement_duplicate'


def test_ocr_explicit_path_and_error(monkeypatch,tmp_path):
    f=tmp_path/'tesseract.exe';f.write_bytes(b'');monkeypatch.setenv('TESSERACT_PATH',str(f));assert executable('tesseract')==str(f.resolve())
    monkeypatch.setenv('TESSERACT_PATH',str(tmp_path/'missing.exe'))
    with pytest.raises(PDFProcessingError,match='TESSERACT_PATH'):executable('tesseract')
    monkeypatch.setenv('PDFINFO_PATH',str(tmp_path/'missing.exe'))
    with pytest.raises(PDFProcessingError,match='PDFINFO_PATH'):read_pdf(b'%PDF-1.7','nu')


def test_api_auth_and_confirmation(monkeypatch):
    from fastapi.testclient import TestClient
    from app.web import app,owner_store
    client=TestClient(app);assert client.post('/api/statements/confirm',json={}).status_code==401
    s=snapshot();rows=[row()];store=Mock();store.snapshot.return_value=s
    def rpc(name,**kw):
        if name=='finance_statement_history':return []
        assert name=='finance_statement_confirm' and kw['p_account']==CARD and len(kw['p_actions'])==1
        return dict(imported=1,linked=0,corrected=0)
    store.rpc.side_effect=rpc
    app.dependency_overrides[owner_store]=lambda:store
    try:
        from app import document_reconciliation as mod
        original=mod.preview;monkeypatch.setattr(mod,'preview',lambda s,h,a,r,now=None:original(s,h,a,r,NOW))
        p=client.post('/api/statements/match',json=dict(account=CARD,rows=rows)).json()
        resp=client.post('/api/statements/confirm',json=payload(p,rows,[action(p['matches'][0])]))
        assert resp.status_code==200 and resp.json()['imported']==1
    finally:app.dependency_overrides.pop(owner_store,None)
