"""Card metadata is separate from ledger debt. New accounts start at zero."""
import re
from datetime import date
from decimal import DecimalException
from app.ledger import money
from app.financial_setup import text


def prepare_card(payload):
    if not isinstance(payload,dict) or set(payload)!={'id','name','credit_limit','cutoff_date','due_date','payment_account','last4','create'}:
        raise ValueError('invalid card fields')
    aid=text(payload['id'],'id',64)
    if not re.fullmatch(r'[a-z][a-z0-9_]*',aid): raise ValueError('invalid id')
    name=text(payload['name'],'name')
    if not isinstance(payload['credit_limit'],str): raise ValueError('decimal string required')
    try: limit=money(payload['credit_limit'])
    except DecimalException: raise ValueError('invalid limit') from None
    if not 0<limit<=money('999999999999.99'): raise ValueError('invalid limit')
    dates=[]
    for key in ('cutoff_date','due_date'):
        v=payload[key]
        if v is not None and (not isinstance(v,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',v)): raise ValueError('invalid date')
        dates.append(date.fromisoformat(v) if v is not None else None)
    if all(dates) and dates[1]<dates[0]: raise ValueError('due before cutoff')
    aliases=payload['last4']
    if not isinstance(aliases,list) or not aliases or len(aliases)>20 or any(not isinstance(x,str) or not re.fullmatch(r'[0-9]{4}',x) for x in aliases) or len(set(aliases))!=len(aliases): raise ValueError('invalid aliases')
    if type(payload['create']) is not bool: raise ValueError('invalid create')
    return dict(p_id=aid,p_name=name,p_limit=str(limit),p_cutoff=payload['cutoff_date'],p_due=payload['due_date'],p_payment=text(payload['payment_account'],'payment account',64),p_last4=aliases,p_create=payload['create'])
