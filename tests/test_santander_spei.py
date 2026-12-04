import json
from pathlib import Path
from html import escape
import pytest
from app.bank_parsers import parse_message
from app.gmail import classify

EXAMPLES = json.loads((Path(__file__).resolve().parents[1] / 'examples/bank_messages.json').read_text(encoding='utf-8'))
SPEI = EXAMPLES[-1]

@pytest.mark.parametrize('sender', ['santander@envio.santander.com.mx', 'notificacion@operaciones.santander.com.mx'])
@pytest.mark.parametrize('subject', ['Confirmación de pago a TDC', 'CONFIRMACIÓN DE PAGO A TDC', 'Has recibido un depósito a tu cuenta'])
def test_routing(sender, subject):
    assert classify(sender, subject) == ('santander', 'candidate')

def test_spei_fields():
    result = parse_message(SPEI)
    assert result['status'] == 'parsed', result
    tx = result['transaction']
    assert tx['kind'] == 'transfer_in'
    assert tx['amount'] == '17507.00'
    assert tx['currency_evidence'] == 'explicit'
    assert tx['occurred_at'] == '2026-12-02T11:02:00-06:00'
    assert tx['date_source'] == 'body'
    assert tx['source_last4'] == '5678'
    assert tx['destination_last4'] == '1234'
    assert tx['origin_institution'] == 'MexPago'
    assert tx['reference'] == '20261202EXAMPLE000001'
    assert tx['payment_concept'] == 'EMPRESA EJEMPLO Bill.com TEST'
    assert tx['destination_institution'] == 'SANTANDER'

def test_spei_html():
    body = SPEI['body_text']
    for label in ('Fecha:', 'Hora:', 'Banco emisor:', 'Cuenta origen:', 'Clave de rastreo:', 'Concepto de pago:'):
        body = body.replace(label, '</td></tr><tr><td>' + label + '</td><td>')
    result = parse_message(dict(SPEI, body_text='', body_html='<table><tr><td>'+body+'</td></tr></table>'))
    assert result['transaction'] == parse_message(SPEI)['transaction']

@pytest.mark.parametrize('old,new', [('MXN','USD'), ('02/12/2026','31/02/2026'), ('20261202EXAMPLE000001',''), ('$17,507.00','$0.00'), ('Cuenta origen: 5678','Cuenta origen: 12345')])
def test_spei_invalid(old,new):
    assert parse_message(dict(SPEI, body_text=SPEI['body_text'].replace(old,new)))['status'] == 'review'

def test_payment_actual_subject():
    tx = parse_message(EXAMPLES[3])['transaction']
    assert tx['kind'] == 'credit_card_payment'
    assert tx['source_last4'] is None
    assert tx['date_source'] == 'received_at_estimate'
    assert tx['origin_institution'] is None

@pytest.mark.parametrize('message', EXAMPLES)
def test_all_fixtures(message):
    assert parse_message(message)['status'] == 'parsed'
