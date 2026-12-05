"""Owner-scoped reconciliation commands. SQL is the authoritative atomic writer."""
from datetime import datetime
from uuid import UUID
from app.ledger import money, ZERO, instant
from app.dashboard import TZ
from app.gmail_import import digest
from app.supabase_store import restore
from app.manual_transactions import prepare_manual

EDITABLE = {'expense','income','transfer','card_payment'}
LINK_KINDS = {'card_purchase':{'expense'},'credit_card_payment':{'card_payment'},'transfer_in':{'income','transfer'},'transfer_out':{'expense','transfer'}}

def context_view(snapshot, audit):
    ledger = restore(snapshot).ledger
    candidates=[]
    for j in sorted(ledger.journals.values(),key=lambda j:(j.at,j.id),reverse=True):
        if j.kind not in EDITABLE: continue
        d,c=j.entries
        candidates.append(dict(id=j.id,kind=j.kind,at=j.at.isoformat(),description=j.description,amount=str(d.debit),source=c.account if c.account in ledger.accounts else None,destination=d.account if d.account in ledger.accounts else None))
    return {'token': digest(snapshot), 'balances': {k:str(v) for k,v in ledger.summary()['balances'].items()}, 'audit':audit, 'candidates':candidates}

def command(payload, snapshot, now=None):
    now = now or datetime.now(TZ)
    if payload.get('token') != digest(snapshot):
        raise RuntimeError('stale preview')
    rid = str(UUID(payload['request_id']))
    reason = payload['reason'].strip()
    if not 1 <= len(reason) <= 500 or payload.get('confirm') is not True:
        raise ValueError('confirmation and reason required')
    action = payload['action']
    ledger = restore(snapshot).ledger
    data = dict(action=action, reason=reason)
    if action == 'balance':
        account = payload['account_id']; reported = money(payload['reported_balance'])
        if abs(reported) > money('999999999999.99') or account not in ledger.accounts:
            raise ValueError('invalid balance')
        before = ledger.balance(account)
        if reported != before and payload.get('adjust') is not True:
            raise ValueError('explicit adjustment required')
        data.update(account_id=account, reported_balance=str(reported), expected_balance=str(before), adjust=payload.get('adjust') is True)
    elif action in ('correct','cancel'):
        jid = payload['journal_id']; original = ledger.journals.get(jid)
        if original is None or original.kind not in EDITABLE:
            raise ValueError('movement cannot be changed')
        data['journal_id'] = jid
        if action == 'correct':
            data['journal'] = manual_data(payload,ledger,rid,now, original.kind)
    elif action in ('link','post','discard'):
        mid=payload['message_id']
        event=next((e for e in snapshot['events'] if e['message_id']==mid and e['status']=='review'),None)
        if event is None: raise ValueError('notification no longer pending')
        data['message_id']=mid
        if action=='link':
            jid=payload['journal_id']; j=ledger.journals.get(jid)
            t=event['evidence'].get('transaction') or {}
            if not j or j.kind not in EDITABLE or j.kind not in LINK_KINDS.get(t.get('kind'),set()) or t.get('currency')!='MXN' or money(t['amount'])!=sum(e.debit for e in j.entries):
                raise ValueError('link requires matching amount and currency')
            data['journal_id']=jid
        elif action=='post':
            data['journal']=manual_data(payload,ledger,rid,now)
    else: raise ValueError('unknown action')
    return dict(p_expected=snapshot,p_request=rid,p_command=data)

def manual_data(payload, ledger, rid, now, required_kind=None):
    # Validate without mutating the original ledger (manual validator records a journal).
    from copy import deepcopy
    fields={k:payload[k] for k in ('kind','amount','at','source','destination','description')}
    if required_kind is not None and fields['kind']!=required_kind:
        raise ValueError('changing movement kind is not supported')
    fields['request_id']=rid
    data=prepare_manual(fields,deepcopy(ledger),now)
    return {k[2:]:v for k,v in data.items()}
