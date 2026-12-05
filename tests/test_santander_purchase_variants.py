import pytest
from app.bank_parsers import parse_message

# Minimal fixture based on the notification format, with no personal metadata.
BODY = ('Te informamos que se ha realizado unacompra en el comercio '
        'UBR* PENDING.UBER.COM con tu tarjeta de TDC terminaci\u00f3n **0504, '
        'por un monto de $$79.96 MXN.\r\n\r\nEl 05/12/2026 a las 07:46:57 hrs.')


def message(body=BODY, **changes):
    return dict(dict(sender='notificacion@operaciones.santander.com.mx',
                     subject='Pago/Compra con Tarjeta Santander',
                     message_id='variant-test', body_text=body,
                     received_at='2026-12-05T13:46:59+00:00'), **changes)


@pytest.mark.parametrize('space', ['', ' ', '\r\n'])
@pytest.mark.parametrize('symbol', ['$', '$$'])
def test_purchase_variants(space, symbol):
    body = BODY.replace('unacompra', 'una'+space+'compra').replace('$$',symbol)
    result = parse_message(message(body))
    assert result['status'] == 'parsed', result
    tx = result['transaction']
    assert tx['kind'] == 'card_purchase'
    assert tx['amount'] == '79.96'
    assert tx['currency'] == 'MXN'
    assert tx['currency_evidence'] == 'explicit'
    assert tx['occurred_at'] == '2026-12-05T07:46:57-06:00'
    assert tx['date_source'] == 'body'
    assert tx['source_last4'] == '0504'
    assert tx['merchant'] == 'UBR* PENDING.UBER.COM'


def test_html_only():
    result = parse_message(message('', body_html='<p>'+BODY.replace('unacompra','una compra')+'</p>'))
    assert result['status'] == 'parsed'
    assert result['transaction']['amount'] == '79.96'


@pytest.mark.parametrize('body', [BODY.replace('$$','$$$'), BODY.replace('79.96','0.00'),
                                  BODY.replace('MXN','USD'), BODY.replace('79.96','79.9'),
                                  BODY.replace('**0504','**'), BODY.replace('05/12/2026','31/02/2026')])
def test_invalid_variant_still_requires_review(body):
    result = parse_message(message(body))
    assert result['status'] == 'review'
    assert result['transaction'] is None


def test_unrecognized_sender():
    assert parse_message(message(sender='unknown@example.org'))['status'] == 'review'
