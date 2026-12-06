"""Closed-day yield estimates and explicit monthly reconciliation."""
from datetime import datetime, time, timedelta
from decimal import Decimal
import hashlib
import json
from app.ledger import instant, money, ZERO
from app.yield_engine import simulate, parse_day, amount
from app.yield_management import TZ


def fingerprint(snapshot, rates, checkpoints):
    return hashlib.sha256(json.dumps([snapshot,rates,checkpoints],sort_keys=True,separators=(',',':')).encode()).hexdigest()


def preview(snapshot, rates, checkpoints, account, through, today=None):
    today=today or datetime.now(TZ).date()
    end=parse_day(through)
    activation=max(instant(snapshot['profile']['activated_at']),instant(next((a['opened_at'] for a in snapshot['accounts'] if a['account_id']==account and a.get('opened_at')),snapshot['profile']['activated_at']))).astimezone(TZ)
    if end>=today or end<activation.date(): raise ValueError('choose a closed day after activation')
    if not any(a['account_id']==account and a['kind']=='asset' and a['institution']!='cash' and not a.get('archived_at') for a in snapshot['accounts']): raise ValueError('invalid account')
    schedules=[r for r in rates if r['account_id']==account]
    if not schedules: raise ValueError('configure rates first')
    last=max((c for c in checkpoints if c['account_id']==account),key=lambda c:c['through'],default=None)
    start=activation.date()+timedelta(days=1)
    if activation.time()==time.min: start=activation.date()
    if last:
        last_day=parse_day(last['through'])
        if end<=last_day: raise ValueError('period already reconciled')
        start=last_day+timedelta(days=1)
    journals={j['journal_id']:j for j in snapshot['journals']}
    flows={}; opening=ZERO; confirmed=ZERO; anchor=ZERO; existing_yield=False
    for e in snapshot['entries']:
        if e['account_id']!=account: continue
        j=journals[e['journal_id']]; day=instant(j['occurred_at']).astimezone(TZ).date()
        delta=money(e['debit'])-money(e['credit'])
        if day>end: continue
        confirmed+=delta
        if last and day<=last_day: anchor+=delta
        if day<start or j['kind']=='opening': opening+=delta
        else:
            flows[day]=flows.get(day,ZERO)+delta
            if j['kind']=='yield': existing_yield=True
    if last and anchor!=money(last['reported_balance']): raise ValueError('prior reconciled balance changed; review historical movements first')
    first=min(parse_day(r['effective']) for r in schedules)
    modeled=max(start,first)
    incomplete=modeled>start or existing_yield or activation.time()!=time.min and not last
    estimate=None
    if modeled<=end and not existing_yield:
        opening+=sum((v for d,v in flows.items() if d<modeled),ZERO)
        if opening>=0:
            result=simulate(dict(start=modeled.isoformat(),end=end.isoformat(),opening=str(opening),rates=schedules,movements={d.isoformat():str(v) for d,v in flows.items() if d>=modeled}))
            estimate=money(result['summary']['unconfirmed_yield'])
    return dict(account_id=account,through=through,start=start.isoformat(),modeled_from=modeled.isoformat(),confirmed_balance=str(confirmed),estimated_yield=str(estimate) if estimate is not None else None,projected_balance=str(confirmed+estimate) if estimate is not None else None,partial=bool(incomplete or estimate is None),token=fingerprint(snapshot,rates,checkpoints))


def confirmation(payload, snapshot, rates, checkpoints, today=None):
    if set(payload)!={'account_id','through','reported_balance','actual_yield','token','confirm'} or payload['confirm']!='ONLY_YIELD': raise ValueError('explicit confirmation required')
    p=preview(snapshot,rates,checkpoints,payload['account_id'],payload['through'],today)
    if p['token']!=payload['token']: raise RuntimeError('stale preview')
    reported, actual=amount(payload['reported_balance']),amount(payload['actual_yield'])
    if reported<ZERO or actual<ZERO or reported>Decimal('999999999999.99') or actual>Decimal('999999999999.99') or reported-money(p['confirmed_balance'])!=actual: raise ValueError('difference must equal explicitly confirmed yield; review other movements')
    return dict(p_account=p['account_id'],p_through=p['through'],p_reported=str(reported),p_actual=str(actual),p_expected=snapshot,p_rates=rates,p_checkpoints=checkpoints)
