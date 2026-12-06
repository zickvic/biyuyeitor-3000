"""Preview-bound manual Gmail import and shared planner; no raw mail persistence."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from uuid import UUID
from zoneinfo import ZoneInfo
from app.bank_parsers import parse_message
from app.gmail import classify
from app.ledger import instant, money
from app.supabase_store import Store, plan, restore

TZ = ZoneInfo('America/Mexico_City')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()


def prepare(context, messages, owner, now=None):
    snap = context['snapshot']
    if not snap['profile']:
        raise ValueError('Initialize the target profile first')
    settings = context['settings'] or {}
    checkpoints = context['checkpoints']
    now = now or datetime.now(timezone.utc)
    known = {e['message_id']: e for e in snap['events']}
    rows = []
    skipped = []
    seen = set()
    for msg in messages:
        mid = msg['message_id']
        if mid in seen:
            continue
        seen.add(mid)
        bank, routing = classify(msg.get('sender', ''), msg.get('subject', ''))
        if bank is None:
            skipped.append(mid)
            continue
        if mid in known:
            # Stored evidence is immutable, including already reviewed messages.
            continue
        rows.append(parse_message(msg, str(TZ)))
    # Guard all candidates including previously pending evidence. Conservative by bank:
    # where there is ambiguity, do not mutate an already reconciled account.
    from app.transaction_resolver import institution
    accounts = snap['accounts']
    document_ledger = restore(snap).ledger
    document_ids = {j['journal_id'] for j in snap['journals'] if j['journal_id'].startswith('statement:')}
    document_history=context.get('statement_history',[])
    document_ids.update(x['journal_id'] for x in document_history)
    # Keep the guard after a correction of a statement-origin journal.
    for _ in range(len(snap.get('corrections',[]))):
        for c in snap.get('corrections',[]):
            if c['original'] in document_ids and c.get('replacement'): document_ids.add(c['replacement'])
    def guard(row):
        t = row['transaction']
        at = instant(t['occurred_at'])
        if at > now:
            return 'future_operation'
        banks = {institution(row['bank']), institution(t.get('origin_institution')), institution(t.get('destination_institution'))} - {''}
        if any(a.get('archived_at') and institution(a['institution']) in banks and (not (t.get('source_last4') or t.get('destination_last4')) or bool(set(a.get('last4',[])) & {t.get('source_last4'),t.get('destination_last4')})) for a in accounts):
            return 'archived_account'
        if any(a.get('opened_at') and institution(a['institution']) in banks and at < instant(a['opened_at']) for a in accounts):
            return 'before_account_opening'
        # A different message containing the same purchase is not safe to post twice.
        if t['kind'] == 'card_purchase':
            from app.document_reconciliation import near_amount, merchant
            cards={a['account_id'] for a in accounts if a['kind']=='liability' and institution(a['institution'])==institution(row['bank']) and (not t.get('source_last4') or t['source_last4'] in a.get('last4',[]))}
            for item in document_history:
                evidence=item['row_data']
                if item['account_id'] in cards and evidence['kind']=='expense' and abs((datetime.fromisoformat(evidence['date']).date()-at.astimezone(TZ).date()).days)<=3:
                    a=money(evidence['amount']); b=money(t['amount'])
                    if a==b or near_amount(b,a,t.get('merchant') or '',evidence['description']): return 'possible_statement_duplicate'
            for j in document_ledger.journals.values():
                if j.id not in document_ids or j.kind!='expense' or abs((j.at.astimezone(TZ).date()-at.astimezone(TZ).date()).days)>3: continue
                for entry in j.entries:
                    if entry.account in cards and entry.credit>0 and (entry.credit==money(t['amount']) or near_amount(money(t['amount']),entry.credit,t.get('merchant') or '',j.description)):
                        return 'possible_statement_duplicate'
            for e in list(known.values()) + [{'message_id': r['message_id'], 'evidence': r} for r in rows]:
                other = e['evidence'].get('transaction') or {}
                if e['message_id'] == row['message_id'] or e['evidence'].get('bank') != row['bank']:
                    continue
                if all(other.get(k)==t.get(k) for k in ('kind','amount','currency','occurred_at','source_last4','merchant')):
                    return 'possible_duplicate_notification'
                # A pending authorization and a later final platform charge may
                # be the same ride. Keep the second in review, not as a new debt.
                desc, prior_desc = t.get('merchant') or '', other.get('merchant') or ''
                if (t.get('source_last4') and other.get('source_last4') == t['source_last4']
                    and other.get('kind') == 'card_purchase' and other.get('currency') == t['currency']
                    and merchant(desc) == merchant(prior_desc) and merchant(desc) in ('uber','didi')
                    and ('pending' in desc.casefold() or 'pending' in prior_desc.casefold())):
                    try:
                        days = abs((instant(other.get('occurred_at')).astimezone(TZ).date() - at.astimezone(TZ).date()).days)
                        a, b = money(t['amount']), money(other['amount'])
                        if days <= 3 and (a == b or (near_amount(b,a,prior_desc,desc) if 'pending' in desc.casefold() else near_amount(a,b,desc,prior_desc))):
                            return 'possible_provisional_notification'
                    except (ValueError, TypeError, ArithmeticError, KeyError):
                        pass
        candidates = {a['account_id'] for a in accounts if institution(a['institution']) in banks}
        if any(c['account_id'] in candidates and c['through'] >= at.astimezone(TZ).date().isoformat() for c in checkpoints):
            return 'reconciled_period'
        return None
    events, results, summary = plan(snap, rows, settings.get('income_rules', []), settings.get('own_names', []), guard=guard)
    # Review details contain only parsed evidence; never save raw MIME or HTML.
    result = dict(owner=owner, activated_at=snap['profile']['activated_at'], fetched=len(messages), ignored=len(skipped), writes=len(events), new_journals=len({e['journal']['id'] for e in events if e['status']=='posted'} - {j['journal_id'] for j in snap['journals']}), changes=events, results=results, before=restore(snap).ledger.summary(), after=summary)
    result['token'] = digest([owner, context, events])
    return result


def run(store, messages, token=None):
    context = store.rpc('finance_gmail_context')
    result = prepare(context, messages, store.owner)
    if token is not None:
        if token != result['token']:
            raise ValueError('Preview changed; run dry run again')
        if result['changes']:
            store.rpc('finance_apply_gmail', p_expected=context, p_events=result['changes'])
    return dict(mode='applied' if token is not None else 'dry_run', **result)


def main():
    from dotenv import load_dotenv
    load_dotenv(override=False)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--owner', required=True, help='Explicit target Supabase user UUID')
    p.add_argument('--limit', type=int, choices=range(1,101), default=25)
    p.add_argument('--apply', metavar='PREVIEW_TOKEN', help='Apply exactly the reviewed preview')
    p.add_argument('--review', action='store_true', help='Read persisted review queue without Gmail')
    args = p.parse_args()
    owner = str(UUID(args.owner))
    if owner != str(UUID(os.environ['GMAIL_IMPORT_USER_ID'])):
        p.error('Target must match GMAIL_IMPORT_USER_ID; never use a company project')
    if args.review and args.apply:
        p.error('--review cannot be combined with --apply')
    store = Store(os.environ['SUPABASE_URL'], os.environ['SUPABASE_SECRET_KEY'], owner)
    if args.review:
        result = [e for e in store.snapshot()['events'] if e['status']=='review']
    else:
        from app.gmail_auth import connect
        from app.gmail import preview
        result = run(store, preview(connect(interactive=False), args.limit, True), args.apply)
    print(json.dumps(result, ensure_ascii=True, indent=2, default=str))

if __name__ == '__main__':
    main()
