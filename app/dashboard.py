"""Read-only historical dashboard derived from posted ledger journals."""
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
from app.ledger import ZERO

TZ = ZoneInfo('America/Mexico_City')


def dashboard(ledger, now=None):
    now = now or datetime.now(TZ)
    today = now.astimezone(TZ).date()
    activated = ledger.activated_at.astimezone(TZ).date()
    first = max(activated, today - timedelta(days=364))
    daily = {}
    activity = []
    opening = ZERO
    for j in sorted(ledger.journals.values(), key=lambda j: (j.at, j.id)):
        if j.at > now:
            continue
        day = j.at.astimezone(TZ).date()
        change = sum((e.debit-e.credit for e in j.entries if e.account in ledger.accounts), ZERO)
        daily[day] = daily.get(day, ZERO) + change
        if j.kind == 'opening':
            if j.at == ledger.activated_at: opening += change
        else:
            amount = sum((e.debit for e in j.entries), ZERO)
            activity.append({'id':j.id,'kind':j.kind,'at':j.at.isoformat(), 'description':j.description,'amount':str(amount), 'net_change':str(change), 'accounts':[e.account for e in sorted(j.entries,key=lambda e:e.credit,reverse=True) if e.account in ledger.accounts]})
    value = sum((v for d,v in daily.items() if d < first), ZERO)
    points = []
    day = first
    while day <= today:
        value += daily.get(day, ZERO)
        points.append({'date':day.isoformat(),'net_worth':str(value)})
        day += timedelta(days=1)
    return {'history':points,'opening_net_worth':str(opening),'activity':list(reversed(activity[-8:])), 'as_of':now.isoformat()}
