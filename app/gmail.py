"""Read-only ingestion; sender/subject match is routing, not proof of authenticity."""
import base64
import unicodedata
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from html.parser import HTMLParser

RULES = {
    'santander': (('santander@envio.santander.com.mx','notificacion@operaciones.santander.com.mx'), ('Pago/Compra con Tarjeta Santander','Confirmación de transferencia','Has recibido un depósito a tu cuenta','Confirmación de pago a TDC')),
    'nu': (('nu@nu.com.mx',), ('Tu transferencia fue exitosa','¡Recibiste una transferencia!')),
    'mercado_pago': (('info@mercadopago.com.mx',), ('¡Enviamos tu transferencia!',)),
}

def normalize(s):
    return ' '.join(unicodedata.normalize('NFC', s).casefold().split())

def classify(sender, subject):
    address = parseaddr(sender)[1].lower()
    for bank, (addresses, subjects) in RULES.items():
        if address in addresses:
            return bank, 'candidate' if normalize(subject) in map(normalize, subjects) else 'unknown_subject'
    return None, 'unknown_sender'

class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.chunks = []
        self.hidden = 0
    def handle_starttag(self, tag, attrs):
        if tag in ('script','style','head'): self.hidden += 1
        elif tag in ('br','p','div','tr','td','li','table'): self.chunks.append('\n')
    def handle_endtag(self, tag):
        if tag in ('script','style','head'): self.hidden = max(0,self.hidden-1)
        elif tag in ('p','div','tr','td','li'): self.chunks.append('\n')
    def handle_data(self, data):
        if not self.hidden: self.chunks.append(data)

def parse_raw(record, include_body=False):
    raw = record['raw']
    msg = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw + '=' * (-len(raw)%4)))
    sender, subject = str(msg.get('From','')), str(msg.get('Subject',''))
    bank, status = classify(sender, subject)
    result = dict(message_id=record['id'], thread_id=record.get('threadId'), internet_message_id=str(msg.get('Message-ID','')), sender=sender, subject=subject, bank=bank, routing_status=status, sent_header=str(msg.get('Date','')), received_at=datetime.fromtimestamp(int(record['internalDate'])/1000, timezone.utc).isoformat())
    if include_body and status == 'candidate':
        plain = msg.get_body(preferencelist=('plain',))
        html = msg.get_body(preferencelist=('html',))
        result['body_html'] = html.get_content() if html else None
        if plain and plain.get_content().strip():
            result['body_text'] = plain.get_content()
        elif html:
            parser = HTMLText(); parser.feed(result['body_html']); result['body_text'] = '\n'.join(s.strip() for s in ''.join(parser.chunks).splitlines() if s.strip())
        else:
            result['body_text'] = None
    return result

def preview(service, limit=5, include_body=False, all_senders=False):
    if not 1 <= limit <= 100: raise ValueError('Limit must be 1–100')
    query = '{' + ' '.join('from:'+a for addresses,_ in RULES.values() for a in addresses) + '}'
    api = service.users().messages()
    results, seen, page = [], set(), None
    while len(results) < limit:
        args = dict(userId='me', maxResults=min(100,limit-len(results)), includeSpamTrash=False)
        if not all_senders: args['q'] = query
        if page: args['pageToken'] = page
        response = api.list(**args).execute(num_retries=2)
        for item in response.get('messages', []):
            if item['id'] in seen: continue
            seen.add(item['id'])
            record = api.get(userId='me', id=item['id'], format='raw').execute(num_retries=2)
            results.append(parse_raw(record, include_body))
            if len(results) == limit: break
        page = response.get('nextPageToken')
        if not page: break
    return results
