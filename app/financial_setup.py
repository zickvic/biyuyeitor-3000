"""Validate an opening snapshot before any database write."""
import re
from datetime import datetime, timezone
from decimal import InvalidOperation
from app.ledger import Account, Ledger, instant, money
from app.transaction_resolver import institution


def text(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f'invalid {field}')
    return value.strip()


def prepare(config, now=None):
    if not isinstance(config, dict) or set(config) - {'activated_at','accounts','income_rules','own_names'}:
        raise ValueError('invalid setup fields')
    at = instant(config.get('activated_at'))
    if at > (now or datetime.now(timezone.utc)):
        raise ValueError('activation cannot be in the future')
    rows = config.get('accounts')
    if not isinstance(rows,list) or not rows or len(rows)>100:
        raise ValueError('provide 1 to 100 accounts')
    accounts=[]; names={}; aliases=set()
    for row in rows:
        if not isinstance(row,dict) or set(row)-{'id','name','institution','kind','last4','opening','payment_account'}:
            raise ValueError('invalid account fields')
        aid=text(row.get('id'),'account id',64)
        if not re.fullmatch(r'[a-z][a-z0-9_]*',aid): raise ValueError('invalid account id')
        bank=institution(text(row.get('institution'),'institution',64))
        if not bank: raise ValueError('invalid institution')
        bank={'mercadopago':'mercado_pago'}.get(bank,bank)
        kind=row.get('kind')
        if kind not in ('asset','liability'): raise ValueError('invalid account kind')
        last4=row.get('last4',[])
        if isinstance(last4,list): last4=[x for x in last4 if not isinstance(x,str) or x.strip()] 
        if not isinstance(last4,list) or any(not isinstance(x,str) or not re.fullmatch(r'[0-9]{4}',x) for x in last4): raise ValueError('invalid last4')
        for alias in last4:
            key=(bank,kind,alias)
            if key in aliases: raise ValueError('Terminación duplicada en cuentas de la misma institución y tipo')
            aliases.add(key)
        opening=row.get('opening')
        if not isinstance(opening,str): raise ValueError('opening must be a decimal string')
        try: amount=money(opening)
        except (InvalidOperation,ValueError): raise ValueError('invalid opening amount') from None
        if not 0<=amount<=money('999999999999.99'): raise ValueError('opening outside allowed range')
        payment=row.get('payment_account')
        if kind=='liability' and not isinstance(payment,str): raise ValueError('credit card requires payment account')
        if kind=='asset' and payment is not None: raise ValueError('asset cannot have payment account')
        accounts.append(dict(id=aid,institution=bank,kind=kind,last4=last4,opening=str(amount),payment_account=payment))
        names[aid]=text(row.get('name'),'account name')
    ledger=Ledger([Account(**a) for a in accounts],at)
    for a in accounts:
        if a['kind']=='liability' and ledger.accounts[a['payment_account']].institution!=a['institution']:
            raise ValueError('payment account must belong to same institution')
    own=config.get('own_names',[]); rules=config.get('income_rules',[])
    if not isinstance(own,list) or not isinstance(rules,list): raise ValueError('invalid resolver settings')
    own=[text(x,'owner alias') for x in own]
    normalized=[]
    for rule in rules:
        if not isinstance(rule,dict) or set(rule)!={'bank','origin','concept'}: raise ValueError('invalid income rule')
        normalized.append({k:text(v,k) for k,v in rule.items()})
    return dict(activated_at=at.isoformat(),accounts=accounts,settings=dict(account_names=names,own_names=own,income_rules=normalized)),ledger.summary()
