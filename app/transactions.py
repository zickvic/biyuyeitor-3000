"""Read-only, owner-scoped transaction history. One row per posted journal."""
from datetime import date, datetime
from app.dashboard import TZ
from app.ledger import ZERO
import unicodedata

KINDS = {'expense','income','yield','transfer','card_payment','adjustment'}

def normalize(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', value.casefold()) if not unicodedata.combining(c))

def transactions(ledger, *, query='', kind='', account='', start='', end='', page=1, limit=25, now=None, classifications=None, category=""):
    now = now or datetime.now(TZ)
    if kind and kind not in KINDS or account and account not in ledger.accounts or not 1 <= limit <= 100 or page < 1:
        raise ValueError('invalid filter')
    start_date = date.fromisoformat(start) if start else None
    end_date = date.fromisoformat(end) if end else None
    if start_date and end_date and start_date > end_date:
        raise ValueError('invalid date range')
    rows = []
    for j in sorted(ledger.journals.values(), key=lambda j:(j.at,j.id), reverse=True):
        if j.kind == 'opening' or j.at > now or (kind and j.kind != kind):
            continue
        day = j.at.astimezone(TZ).date()
        if (start_date and day < start_date) or (end_date and day > end_date):
            continue
        entries = [e for e in j.entries if e.account in ledger.accounts]
        ids = [e.account for e in entries]
        if account and account not in ids:
            continue
        source = [e.account for e in entries if e.credit > ZERO]
        destination = [e.account for e in entries if e.debit > ZERO]
        alias=(classifications or {}).get(j.id,{}).get('display_name') or ''
        haystack = ' '.join([j.description,alias,j.id,j.kind,*ids,*(ledger.accounts[a].institution for a in ids)])
        if normalize(query.strip()) not in normalize(haystack):
            continue
        rows.append(dict(id=j.id,kind=j.kind,at=j.at.isoformat(),description=j.description,amount=str(sum((e.debit for e in j.entries),ZERO)),net_change=str(sum((e.debit-e.credit for e in entries),ZERO)),source=source,destination=destination))
    if classifications is not None:
        for row in rows: row.update(classifications.get(row["id"],{}))
        if category: rows=[r for r in rows if (r["kind"] in ("expense","income") and ((category=="none" and not r.get("category")) or (r.get("category") and str(r["category"]["id"])==category)))]
    offset=(page-1)*limit
    result=dict(items=rows[offset:offset+limit],total=len(rows),page=page,limit=limit)
    if classifications is not None:
        from app.categories import breakdown
        result["breakdown"]=breakdown(rows)
    return result
