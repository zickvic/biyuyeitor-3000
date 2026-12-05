"""Validate user-entered transactions using the existing double-entry ledger."""
from datetime import datetime
from uuid import UUID
from app.dashboard import TZ
from app.ledger import money


def prepare_manual(payload, ledger, now=None):
    if set(payload) != {'request_id','kind','amount','at','source','destination','description'}:
        raise ValueError('Campos de movimiento inválidos')
    rid = str(UUID(payload['request_id']))
    kind = payload['kind']
    src, dst = payload['source'], payload['destination']
    if kind not in ('expense','income','transfer','card_payment'):
        raise ValueError('Tipo de movimiento inválido')
    if (kind == 'expense' and dst is not None) or (kind == 'income' and src is not None):
        raise ValueError('Cuenta no aplicable')
    if kind == 'card_payment' and (dst not in ledger.accounts or ledger.accounts[dst].payment_account != src):
        raise ValueError('Selecciona la cuenta de pago configurada para esta tarjeta')
    at = datetime.fromisoformat(payload['at'])
    if at.tzinfo is not None:
        raise ValueError('Introduce fecha y hora local de México')
    at = at.replace(tzinfo=TZ)
    if at > (now or datetime.now(TZ)):
        raise ValueError('No se permiten movimientos futuros')
    amount = money(payload['amount'])
    if amount > money('999999999999.99'):
        raise ValueError('Importe fuera de rango')
    description = payload['description'].strip()
    if not description or len(description)>200:
        raise ValueError('Introduce una descripción de hasta 200 caracteres')
    j = ledger.record('manual:'+rid,kind,amount,at,src,dst,description)
    d,c = j.entries
    return dict(p_id=j.id,p_kind=j.kind,p_at=j.at.isoformat(),p_debit=d.account,p_credit=c.account,p_amount=str(d.debit),p_description=j.description)
