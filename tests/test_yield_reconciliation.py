from datetime import date
import pytest
from app.yield_reconciliation import preview, confirmation

TODAY=date(2026,12,5)
RATE=dict(account_id='nu',effective='2026-12-01',basis=365,tiers=[dict(cap='25000',annual_percent='13')])
def snapshot():
 return dict(profile=dict(activated_at='2026-12-01T00:00:00-06:00'),accounts=[dict(account_id='nu',kind='asset',institution='nu')],journals=[dict(journal_id='open',kind='opening',occurred_at='2026-12-01T00:00:00-06:00'),dict(journal_id='out',kind='transfer',occurred_at='2026-12-03T10:00:00-06:00')],entries=[dict(account_id='nu',journal_id='open',debit='30000',credit='0'),dict(account_id='nu',journal_id='out',debit='0',credit='5000')])
def test_preview():
 p=preview(snapshot(),[RATE],[],'nu','2026-12-04',TODAY)
 assert p['confirmed_balance']=='25000.00' and p['estimated_yield']=='35.60' and p['projected_balance']=='25035.60' and not p['partial']
def test_historical():
 p=preview(snapshot(),[RATE],[],'nu','2026-12-02',TODAY)
 assert p['confirmed_balance']=='30000.00' and p['estimated_yield']=='17.80'
def test_partial_rate():
 p=preview(snapshot(),[dict(RATE,effective='2026-12-03')],[],'nu','2026-12-04',TODAY)
 assert p['partial'] and p['estimated_yield']=='17.80'
def test_intraday_activation():
 s=snapshot();s['profile']['activated_at']='2026-12-01T11:00:00-06:00'
 p=preview(s,[RATE],[],'nu','2026-12-04',TODAY)
 assert p['partial'] and p['estimated_yield']=='26.70'
def test_current_day_rejected():
 with pytest.raises(ValueError):preview(snapshot(),[RATE],[],'nu','2026-12-05',TODAY)
def payload(s):
 p=preview(s,[RATE],[],'nu','2026-12-04',TODAY)
 return dict(account_id='nu',through=p['through'],reported_balance='25035.00',actual_yield='35.00',token=p['token'],confirm='ONLY_YIELD')
def test_confirm():
 s=snapshot(); assert confirmation(payload(s),s,[RATE],[],TODAY)['p_actual']=='35.00'
def test_difference():
 s=snapshot();p=payload(s);p['actual_yield']='30.00'
 with pytest.raises(ValueError):confirmation(p,s,[RATE],[],TODAY)
def test_stale():
 s=snapshot();p=payload(s);s['entries'][1]['credit']='4000'
 with pytest.raises(RuntimeError):confirmation(p,s,[RATE],[],TODAY)
def test_explicit():
 s=snapshot();p=payload(s);p['confirm']=''
 with pytest.raises(ValueError):confirmation(p,s,[RATE],[],TODAY)
def test_checkpoint():
 s=snapshot();cp=[dict(account_id='nu',through='2026-12-02',reported_balance='30000.00',actual_yield='0.00')]
 p=preview(s,[RATE],cp,'nu','2026-12-04',TODAY)
 assert p['estimated_yield']=='17.80' and p['start']=='2026-12-03'
 with pytest.raises(ValueError):preview(s,[RATE],cp,'nu','2026-12-02',TODAY)
 s['entries'][0]['debit']='31000'
 with pytest.raises(ValueError):preview(s,[RATE],cp,'nu','2026-12-04',TODAY)
def test_existing_yield_no_double_estimate():
 s=snapshot();s['journals'][1]['kind']='yield'
 p=preview(s,[RATE],[],'nu','2026-12-04',TODAY)
 assert p['partial'] and p['estimated_yield'] is None
