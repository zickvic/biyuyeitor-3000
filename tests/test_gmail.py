import base64
from email.message import EmailMessage
from unittest.mock import MagicMock
import pytest
from app.gmail import classify, parse_raw, preview
from app.gmail_auth import verify_account, validate_scopes, SCOPE, save_token

@pytest.mark.parametrize('sender,subject,bank', [
('Santander <santander@envio.santander.com.mx>','Pago/Compra con Tarjeta Santander','santander'),
('notificacion@operaciones.santander.com.mx','Confirmación de transferencia','santander'),
('nu@nu.com.mx','¡Recibiste una transferencia!','nu'),
('info@mercadopago.com.mx','¡Enviamos tu transferencia!','mercado_pago')])
def test_route(sender,subject,bank): assert classify(sender,subject)==(bank,'candidate')

def test_unknown():
    assert classify('nu@nu.com.mx','OTP')==('nu','unknown_subject')
    assert classify('fake@example.com','¡Recibiste una transferencia!')==(None,'unknown_sender')

def record(sender='nu@nu.com.mx', ident='1', html=False):
    m=EmailMessage(); m['From']=sender; m['Subject']='¡Recibiste una transferencia!'; m['Message-ID']='<test@example.com>'
    if html: m.set_content('<p>Monto: $100</p><script>secret</script>',subtype='html')
    else:
        m.set_content('Monto: $100'); m.add_alternative('<p>Monto: $100</p>',subtype='html')
    return {'id':ident,'internalDate':'1796300000000','raw':base64.urlsafe_b64encode(m.as_bytes()).decode().rstrip('=')}

def test_mime():
    r=parse_raw(record(),True); assert r['body_text'].strip()=='Monto: $100'; assert '<p>' in r['body_html']; assert r['received_at'].endswith('+00:00')
    assert 'body_text' not in parse_raw(record())
    assert 'body_text' not in parse_raw(record('fake@example.com'),True)

def test_html(): assert parse_raw(record(html=True),True)['body_text']=='Monto: $100'

def test_pagination():
    service=MagicMock(); api=service.users().messages(); api.list.return_value.execute.side_effect=[{'messages':[{'id':'1'}],'nextPageToken':'next'},{'messages':[{'id':'2'}]}]; api.get.return_value.execute.side_effect=[record(),record(ident='2')]
    assert [r['message_id'] for r in preview(service,2)]==['1','2']; assert api.list.call_args.kwargs['pageToken']=='next'; assert 'from:nu@nu.com.mx' in api.list.call_args.kwargs['q']

def test_account():
    s=MagicMock(); s.users().getProfile.return_value.execute.return_value={'emailAddress':'wrong@example.com'}
    with pytest.raises(ValueError): verify_account(s,'finance@example.com')
    assert verify_account(s,'wrong@example.com')=='wrong@example.com'

def test_scopes():
    validate_scopes([SCOPE]);
    with pytest.raises(ValueError): validate_scopes([SCOPE,'extra'])
    with pytest.raises(ValueError): validate_scopes([])

def test_token(tmp_path):
    p=tmp_path/'private'/'token.json'; save_token(p,'first'); save_token(p,'second'); assert p.read_text()=='second'; assert list(p.parent.iterdir())==[p]
