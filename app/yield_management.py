from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
from app.yield_engine import prepare_rates, simulate, daily_yield, amount

TZ = ZoneInfo('America/Mexico_City')

def prepare_schedule(payload):
    if set(payload) != {'account_id','effective','basis','tiers'}:
        raise ValueError('invalid fields')
    account = payload['account_id']
    if not isinstance(account,str) or not account or len(account)>200:
        raise ValueError('invalid account')
    if not isinstance(payload['tiers'],list) or not 1<=len(payload['tiers'])<=20:
        raise ValueError('invalid tiers')
    rate = prepare_rates([payload])[0]
    return dict(p_account=account,p_effective=rate.effective.isoformat(),p_basis=rate.basis,p_tiers=[dict(cap=str(t.cap) if t.cap is not None else None,annual_percent=format(t.annual_percent,'f')) for t in rate.tiers])

def overview(accounts, balances, schedules, today=None):
    today = today or datetime.now(TZ).date()
    start = today + timedelta(days=1)
    result=[]
    for a in accounts:
        if a['kind']!='asset' or a['institution']=='cash' or a.get('archived_at'): continue
        aid=a['account_id']
        rows=sorted([r for r in schedules if r['account_id']==aid],key=lambda r:r['effective'])
        active=[r for r in rows if r['effective']<=today.isoformat()]
        balance=amount(str(balances[aid]))
        item=dict(id=aid,institution=a['institution'],balance=str(balance),rates=rows,active=active[-1] if active else None, daily=None, forecasts=None)
        if active and balance>=0:
            rate=prepare_rates(active)[-1]
            item['daily']=str(daily_yield(balance,rate))
            sim=simulate(dict(start=start.isoformat(),end=(start+timedelta(days=364)).isoformat(),opening=str(balance),rates=rows))
            item['forecasts']={str(n):str(Decimal(sim['days'][n-1]['projected_balance'])-balance) for n in (30,90,365)}
        result.append(item)
    return dict(as_of=today.isoformat(),accounts=result)
