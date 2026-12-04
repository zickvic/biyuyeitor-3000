import pytest
from app.bank_parsers import parse_message

S='santander@envio.santander.com.mx'; N='nu@nu.com.mx'; M='info@mercadopago.com.mx'
PURCHASE='Pago/Compra con Tarjeta Santander'
CASES=[
(S,PURCHASE,'Estimado Cliente: Te informamos que se ha realizado una compra en el comercio OXXO TONATZIN con tu tarjeta de TDC terminación **0504, por un monto de $114.00 MXN. El 03/12/2026 a las 11:56:52 hrs.','card_purchase','114.00'),
(N,'¡Recibiste una transferencia!','Hola, Cliente: PERSONA EJEMPLO hizo una transferencia a tu Cuenta Nu por: Monto: $17,507.54 Fecha: 03 DIC 2026 Hora: 19:37','transfer_in','17507.54'),
(S,'Confirmación de transferencia','Estimado cliente, realizaste una transferencia de tu cuenta terminación 6463 a la cuenta terminación 9142 en NUBANK. Detalles de la operación Importe: $17,507.54 MXP Fecha: 03/12/2026 Hora: 19:37 hrs Referencia: 8964770','transfer_out','17507.54'),
(S,PURCHASE,'CONFIRMACIÓN DE PAGO A TDC Estimado cliente, App Santander le confirma el pago de su tarjeta con terminación 0504 por $14834.28 MXN','credit_card_payment','14834.28'),
(M,'¡Enviamos tu transferencia!','Ya enviamos tu transferencia de $ 3,915.41 Datos del beneficiario Nombre y apellido: PERSONA EJEMPLO Entidad: SANTANDER Número de cuenta: Tarjeta terminada en 2197','transfer_out','3915.41'),
(S,PURCHASE,'Estimado Cliente: Te informamos que se ha realizado una compra en el comercio SUPER RIDEDIDI con tu tarjeta de TDC terminación **0504, por un monto de $119.82 MXN. El 01/12/2026 a las 08:16:00 hrs.','card_purchase','119.82')]

def msg(case):
    return dict(sender=case[0],subject=case[1],body_text=case[2],message_id='example',received_at='2026-12-04T17:00:00+00:00')

@pytest.mark.parametrize('case',CASES)
def test_examples(case):
    r=parse_message(msg(case)); assert r['status']=='parsed',r
    assert r['transaction']['kind']==case[3]; assert r['transaction']['amount']==case[4]
    assert r['transaction']['currency']=='MXN'

def test_fields():
    t=parse_message(msg(CASES[0]))['transaction']; assert t['merchant']=='OXXO TONATZIN'; assert t['source_last4']=='0504'; assert t['occurred_at']=='2026-12-03T11:56:52-06:00'
    t=parse_message(msg(CASES[2]))['transaction']; assert t['destination_last4']=='9142'; assert t['reference']=='8964770'
    t=parse_message(msg(CASES[3]))['transaction']; assert t['source_last4'] is None; assert t['date_source']=='received_at_estimate'

def test_unknown():
    for changes in [dict(sender='other@example.com'),dict(subject='Unknown'),dict(body_text=''),dict(body_text='se ha realizado una compra'),dict(body_text=CASES[0][2].replace('MXN','USD')),dict(body_text=CASES[0][2].replace('03/12/2026','31/02/2026')),dict(body_text=CASES[0][2].replace('$114.00','$0.00'))]:
        assert parse_message(dict(msg(CASES[0]),**changes))['status']=='review'

def test_html():
    m=msg(CASES[0]); m['body_html']='<p>'+m.pop('body_text')+'</p>'; assert parse_message(m)['status']=='parsed'

def test_unsupported():
    assert parse_message(dict(sender=N,subject='Tu transferencia fue exitosa',body_text='Transferencia enviada'))['reason']=='unsupported_template'
