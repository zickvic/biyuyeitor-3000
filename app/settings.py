"""Owner-scoped configuration validation; no financial writes outside RPC."""
import re
from datetime import datetime, timezone
from app.financial_setup import prepare, text
from app.ledger import instant
from app.transaction_resolver import institution


def account_payload(payload, snapshot, now=None):
    if not isinstance(payload,dict) or set(payload)!={'account','create','opening_at'} or type(payload['create']) is not bool:
        raise ValueError('Formato de cuenta inválido')
    create=payload['create']; row=payload['account']
    if not isinstance(row,dict): raise ValueError('Cuenta inválida')
    existing=[a for a in snapshot['accounts'] if a['kind'] in ('asset','liability')]
    aid=row.get('id'); old=next((a for a in existing if a['account_id']==aid),None)
    if create == bool(old): raise ValueError('La cuenta ya existe o no se encontró')
    if old and old.get('archived_at'): raise ValueError('Reactiva la cuenta antes de editarla')
    if row.get('kind')=='liability' and any(a['account_id']==row.get('payment_account') and a.get('archived_at') for a in existing): raise ValueError('La cuenta de pago está archivada')
    if not create and (row.get('kind')!=old['kind'] or institution(row.get('institution'))!=institution(old['institution'])):
        raise ValueError('No se puede cambiar el tipo o institución de una cuenta existente')
    if not create and (row.get('opening')!='0' or payload['opening_at'] is not None): raise ValueError('La edición no modifica saldos')
    at=instant(payload['opening_at']) if create else None
    now=now or datetime.now(timezone.utc)
    activation=instant(snapshot['profile']['activated_at'])
    if create and not activation<=at<=now: raise ValueError('Fecha de apertura fuera del periodo activo')
    others=[dict(id=a['account_id'],name=a['account_id'],institution=a['institution'],kind=a['kind'],last4=a['last4'],opening='0',payment_account=a['payment_account']) for a in existing if a['account_id']!=aid]
    cfg,_=prepare(dict(activated_at=activation.isoformat(),accounts=others+[row]),now=now)
    account=next(a for a in cfg['accounts'] if a['id']==aid)
    account['name']=cfg['settings']['account_names'][aid]
    return dict(p_account=account,p_create=create,p_at=at.isoformat() if at else None,p_expected=snapshot)


def identification(payload):
    if not isinstance(payload,dict) or set(payload)!={'own_names','income_rules'}: raise ValueError('Formato inválido')
    own=payload['own_names']; rules=payload['income_rules']
    if not isinstance(own,list) or not isinstance(rules,list) or len(own)>100 or len(rules)>100: raise ValueError('Máximo 100 nombres o reglas')
    names=list(dict.fromkeys(text(n,'nombre') for n in own))
    normalized=[]
    for r in rules:
        if not isinstance(r,dict) or set(r)-{'bank','origin','concept','enabled'} or not {'bank','origin','concept'}<=set(r) or type(r.get('enabled',True)) is not bool: raise ValueError('Regla inválida')
        rule={k:text(r[k],k) for k in ('bank','origin','concept')}; rule['enabled']=r.get('enabled',True)
        if not institution(rule['bank']) or not institution(rule['origin']): raise ValueError('Banco inválido')
        normalized.append(rule)
    return dict(own_names=names,income_rules=normalized)


def matches_income(rule, bank, origin, concept):
    return bool(rule.get('enabled',True) and rule.get('concept') and rule.get('origin') and institution(bank)==institution(rule['bank']) and institution(origin)==institution(rule['origin']) and rule['concept'].casefold() in (concept or '').casefold())
