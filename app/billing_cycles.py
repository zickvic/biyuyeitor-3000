"""Confirmed statement metadata and calendar projections; no ledger mutations."""
from calendar import monthrange
from datetime import date, datetime
from decimal import DecimalException
from zoneinfo import ZoneInfo
import re
from app.ledger import money

TZ = ZoneInfo('America/Mexico_City')


def parse_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('invalid date')
    return date.fromisoformat(value)


def prepare_statement(payload, today=None):
    if set(payload) != {'account_id','cutoff_date','due_date','statement_balance','interest_free_payment'}:
        raise ValueError('invalid statement fields')
    aid = payload['account_id']
    if not isinstance(aid,str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}',aid):
        raise ValueError('invalid account')
    cutoff, due = map(parse_date, (payload['cutoff_date'],payload['due_date']))
    if cutoff > (today or datetime.now(TZ).date()) or due < cutoff:
        raise ValueError('invalid statement dates')
    amounts=[]
    for key in ('statement_balance','interest_free_payment'):
        if not isinstance(payload[key],str): raise ValueError('decimal string required')
        try: amount=money(payload[key])
        except DecimalException: raise ValueError('invalid amount') from None
        if not 0 <= amount <= money('999999999999.99'): raise ValueError('invalid amount')
        amounts.append(amount)
    balance, interest_free = amounts
    if not interest_free <= balance: raise ValueError('inconsistent statement amounts')
    return dict(p_account=aid,p_cutoff=cutoff.isoformat(),p_due=due.isoformat(),p_balance=str(balance),p_interest_free=str(interest_free))


def next_cycle(cutoff, due, today):
    """Project monthly dates independently from fixed anchor days, not from clamped dates."""
    if cutoff is None or due is None: return None
    c,d=parse_date(cutoff),parse_date(due)
    def shift(anchor,n):
        y,m=divmod(anchor.year*12+anchor.month-1+n,12)
        return date(y,m+1,min(anchor.day,monthrange(y,m+1)[1]))
    n=max(0,(today.year-c.year)*12+today.month-c.month)
    if shift(c,n)<today: n+=1
    return {'cutoff_date':shift(c,n).isoformat(),'due_date':shift(d,n).isoformat()}


def summarize_statement(row, today):
    """Payments are observed, not bank-confirmed allocations to a statement."""
    result=dict(row)
    paid=money(row['paid_observed']); timely=money(row['paid_by_due'])
    target=money(row['interest_free_payment'])
    complete=row['coverage_complete'] is True
    result.update(interest_free_remaining=str(max(money('0'),target-paid)) if complete else None,
                  overdue=today>parse_date(row['due_date']) and timely<target if complete else None)
    return result


def summarize_obligations(cards, statements):
    """Sum known outstanding obligations, without treating unknown cards as zero."""
    by_id = {s['account_id']: s for s in statements}
    unknown = [c['id'] for c in cards if by_id.get(c['id'], {}).get('interest_free_remaining') is None]
    total = sum((money(s['interest_free_remaining']) for s in statements if s['interest_free_remaining'] is not None), money('0'))
    return {'known_remaining': str(total), 'unknown_card_ids': unknown, 'complete': not unknown}
