"""Extract evidence, never post ledger entries or infer account ownership."""
import re
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo
from app.gmail import classify, HTMLText

MONEY = r'\$\s*(\d{1,3}(?:,\d{3})+\.\d{2}|\d+\.\d{2})(?![\d,.])'
# Santander purchase notifications sometimes duplicate the dollar sign.
SANTANDER_PURCHASE_MONEY = r'\${1,2}' + MONEY[len(r'\$'):]
MONTHS = dict(zip('ENE FEB MAR ABR MAY JUN JUL AGO SEP OCT NOV DIC'.split(), range(1,13)))


def parse_message(message, timezone='America/Mexico_City'):
    bank, routing = classify(message.get('sender') or '', message.get('subject') or '')
    result = dict(message_id=message.get('message_id'), bank=bank, status='review', reason=None, transaction=None)
    if routing != 'candidate':
        return dict(result, reason=routing)
    body = message.get('body_text') or ''
    if not body.strip() and message.get('body_html'):
        parser = HTMLText(); parser.feed(message['body_html']); body = ' '.join(parser.chunks)
    body = ' '.join(body.split())
    if not body:
        return dict(result, reason='missing_body')
    def match(pattern):
        m = re.search(pattern, body, re.I)
        if not m: raise ValueError('missing_required_field')
        return m
    def amount(pattern, money_pattern=MONEY):
        value = Decimal(match(pattern + money_pattern).group(1).replace(',', ''))
        if value <= 0: raise ValueError('invalid_amount')
        return str(value)
    def date_time(nu=False):
        if nu:
            d = match(r'Fecha:\s*(\d{1,2})\s+([A-Z]{3})\s+(\d{4})')
            day, month, year = int(d[1]), MONTHS[d[2].upper()], int(d[3])
        else:
            d = match(r'(?:Fecha:|El)\s*(\d{2})/(\d{2})/(\d{4})')
            day, month, year = map(int, d.groups())
        t = match(r'(?:Hora:|a las)\s*(\d{2}):(\d{2})(?::(\d{2}))?')
        return datetime(year,month,day,int(t[1]),int(t[2]),int(t[3] or 0),tzinfo=ZoneInfo(timezone)).isoformat()
    tx = dict(kind=None, amount=None, currency='MXN', currency_evidence='assumed_mxn', occurred_at=None, date_source='unknown', source_last4=None, destination_last4=None, account_type=None, merchant=None, counterparty=None, destination_institution=None, reference=None, origin_institution=None, payment_concept=None)
    try:
        if bank == 'santander' and re.search(r'confirmaci[oó]n de pago a TDC',body,re.I):
            tx.update(kind='credit_card_payment', destination_last4=match(r'tarjeta con terminaci[oó]n\s*(\d{4})')[1], amount=amount(r'por\s*'), account_type='credit_card')
        elif bank == 'santander' and re.search(r'ABONO V[IÍ]A SPEI', body, re.I):
            tx.update(kind='transfer_in', amount=amount(r'recibiste v[ií]a SPEI un abono por\s*'),
                      destination_last4=match(r'a tu cuenta terminaci[oó]n\s*(\d{4})\b')[1],
                      source_last4=match(r'Cuenta origen:\s*(\d{4})\b')[1],
                      origin_institution=match(r'Banco emisor:\s*(.+?)\s+Cuenta origen:')[1],
                      reference=match(r'Clave de rastreo:\s*([A-Z0-9]+)\s+Concepto de pago:')[1],
                      payment_concept=match(r'Concepto de pago:\s*(.+?)(?:\s+El dep[oó]sito ya se encuentra|$)')[1],
                      destination_institution='SANTANDER', occurred_at=date_time())
        elif bank == 'santander' and re.search(r'se ha realizado\s+una\s*compra\b',body,re.I):
            tx.update(kind='card_purchase', merchant=match(r'compra en el comercio\s+(.+?)\s+con tu tarjeta')[1], source_last4=match(r'terminaci[oó]n\s*\**\s*(\d{4})')[1], amount=amount(r'monto de\s*', SANTANDER_PURCHASE_MONEY), account_type='credit_card', occurred_at=date_time())
            match(r'tarjeta de TDC\b')
        elif bank == 'santander' and re.search(r'realizaste una transferencia',body,re.I):
            m=match(r'de tu cuenta terminaci[oó]n\s*(\d{4})\s*a la cuenta terminaci[oó]n\s*(\d{4})\s*en\s+(.+?)(?:\.| Detalles)')
            tx.update(kind='transfer_out',source_last4=m[1],destination_last4=m[2],destination_institution=m[3],amount=amount(r'Importe:\s*'),occurred_at=date_time(),reference=match(r'Referencia:\s*(\d+)')[1])
        elif bank == 'nu' and re.search(r'hizo una transferencia a tu Cuenta Nu',body,re.I):
            tx.update(kind='transfer_in',counterparty=match(r'(?:Hola,\s*[^:]+:\s*)?([^:]+?)\s+hizo una transferencia a tu Cuenta Nu')[1].strip(),amount=amount(r'Monto:\s*'),occurred_at=date_time(True))
        elif bank == 'mercado_pago' and re.search(r'Ya enviamos tu transferencia',body,re.I):
            tx.update(kind='transfer_out',amount=amount(r'Ya enviamos tu transferencia de\s*'),destination_last4=match(r'Tarjeta terminada en\s*(\d{4})')[1],destination_institution=match(r'Entidad:\s*(.+?)\s+N[uú]mero de cuenta:')[1],counterparty=match(r'Nombre y apellido:\s*(.+?)\s+Entidad:')[1])
        else:
            return dict(result,reason='unsupported_template')
        currencies = re.findall(MONEY + r'\s*([A-Z]{3})\b',body)
        if currencies:
            codes={code for _,code in currencies}
            if not codes <= {'MXN','MXP'}: raise ValueError('unsupported_currency')
            tx['currency_evidence']='explicit'
        if tx['occurred_at']:
            tx['date_source']='body'
        elif message.get('received_at'):
            dt=datetime.fromisoformat(message['received_at'].replace('Z','+00:00'))
            if dt.tzinfo is None: raise ValueError('invalid_received_at')
            tx.update(occurred_at=dt.astimezone(ZoneInfo(timezone)).isoformat(),date_source='received_at_estimate')
        return dict(result,status='parsed',transaction=tx)
    except (ValueError, KeyError, ArithmeticError):
        return dict(result,reason='invalid_or_missing_fields')
