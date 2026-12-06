"""Conservative statement reconciliation; only explicit confirmed purchases are posted."""
from collections import Counter
from datetime import date, datetime, time
from decimal import Decimal
from difflib import SequenceMatcher
from uuid import uuid5, NAMESPACE_URL
from app.dashboard import TZ
from app.gmail_import import digest
from app.ledger import money, instant
from app.supabase_store import restore
from app.transactions import normalize


def merchant(s):
    s=normalize(s)
    if 'uber' in s or 'ubr*' in s: return 'uber'
    if 'didi' in s: return 'didi'
    return ' '.join(s.split())


def similarity(a,b):
    return SequenceMatcher(None,merchant(a),merchant(b)).ratio()


def near_amount(a,b,desc,other):
    diff=abs(a-b)
    if not diff: return False
    same_platform=merchant(desc)==merchant(other) and merchant(desc) in ('uber','didi')
    return diff<=min(Decimal('100'),b*Decimal('.20')) if same_platform else similarity(desc,other)>=.75 and diff<=min(Decimal('5'),b*Decimal('.05'))


def preview(snapshot, history, account, rows, now=None):
    now=now or datetime.now(TZ)
    ledger=restore(snapshot).ledger
    if not isinstance(rows,list) or account not in ledger.accounts or ledger.accounts[account].kind!='liability' or len(rows)>500: raise ValueError('invalid card or rows')
    if ledger.accounts[account].archived_at: raise ValueError('reactivate archived account')
    if ledger.accounts[account].institution.lower() not in ('nu','santander'): raise ValueError('unsupported card')
    activation=max(ledger.activated_at,instant(next((a['opened_at'] for a in snapshot['accounts'] if a['account_id']==account and a.get('opened_at')),ledger.activated_at))).astimezone(TZ).date()
    prior={x['row_key']:x for x in history if x['account_id']==account}
    used={x['journal_id'] for x in history}
    corrected={x['original']:x.get('replacement') for x in snapshot.get('corrections',[])}
    def active_id(jid):
        while jid in corrected: jid=corrected[jid]
        return jid
    used |= {active_id(j) for j in tuple(used)}
    counts=Counter(); matches=[]
    for raw in rows:
        d=date.fromisoformat(raw['date']); amount=money(raw['amount']); kind=raw['kind']; desc=raw['description'].strip()
        if not desc or len(desc)>200 or amount<=0 or amount>Decimal('999999999999.99') or kind not in ('expense','card_payment','credit_review'): raise ValueError('invalid movement')
        posted=raw.get('posted_date') or ''
        if posted: date.fromisoformat(posted)
        row=dict(date=d.isoformat(),posted_date=posted,description=desc,amount=str(amount),kind=kind)
        base=digest([account,d.isoformat(),normalize(desc),str(amount),kind]); counts[base]+=1
        key=digest([base,counts[base]])
        candidates=[]
        for j in ledger.journals.values():
            if j.kind!=kind: continue
            jd=j.at.astimezone(TZ).date(); distance=abs((jd-d).days)
            if distance>3: continue
            a=sum((e.credit if kind=='expense' else e.debit) for e in j.entries if e.account==account)
            if not a or not (a==amount or (kind=='expense' and near_amount(amount,a,desc,j.description))): continue
            sim=similarity(desc,j.description)
            score=(40 if a==amount else 0)+(30 if distance==0 else 20 if distance==1 else 10)+round(20*sim)
            candidates.append(dict(id=j.id,description=j.description,date=jd.isoformat(),distance=distance,amount=str(a),score=score,exact=a==amount,linked=j.id in used))
        # Previously cancelled/corrected originals cannot silently reappear as new expenses.
        inactive=False
        for j in snapshot.get('journals',[]):
            if j['journal_id'] not in corrected or j['kind']!=kind: continue
            if abs((instant(j['occurred_at']).astimezone(TZ).date()-d).days)>3: continue
            if any(e['journal_id']==j['journal_id'] and e['account_id']==account and money(e['credit'] if kind=='expense' else e['debit'])==amount for e in snapshot['entries']): inactive=True
        if key in prior:
            linked_journal=ledger.journals.get(active_id(prior[key]['journal_id']))
            status='linked' if linked_journal and linked_journal.kind==kind and any(e.account==account and (e.credit if kind=='expense' else e.debit)==amount for e in linked_journal.entries) else 'review'
        elif d<activation: status='historical'
        elif d==activation or d>now.astimezone(TZ).date() or kind=='credit_review': status='review'
        elif inactive or any(c['linked'] for c in candidates): status='review'
        elif len(candidates)>1: status='ambiguous'
        elif candidates:
            c=candidates[0]; status='candidate' if c['exact'] and (c['distance']==0 or c['score']>=80) else 'review' if c['exact'] else 'discrepancy'
        elif kind=='expense': status='missing'
        else: status='review'
        eligible=key not in prior and activation<d<=now.astimezone(TZ).date() and kind!='credit_review'
        matches.append(dict(row=row,row_key=key,status=status,eligible=eligible,allow_distinct=eligible and kind=='expense' and not inactive and bool(candidates),candidates=sorted(candidates,key=lambda c:(-c['score'],c['id']))))
    shared=Counter(c['id'] for m in matches if m['status'] not in ('historical','linked') for c in m['candidates'])
    for m in matches:
        if m['status'] in ('candidate','discrepancy') and any(shared[c['id']]>1 for c in m['candidates']): m['status']='ambiguous'
        m['allow_distinct']=m['allow_distinct'] and m['status'] in ('review','ambiguous','discrepancy')
    return {'matches':matches,'token':digest([snapshot,history,account,[m['row'] for m in matches]])}


def prepare_confirmation(payload,snapshot,history,now=None):
    account=payload['account']; rows=payload['rows']; current=preview(snapshot,history,account,rows,now)
    if payload.get('token')!=current['token']: raise RuntimeError('stale preview')
    if payload.get('confirm') is not True: raise ValueError('confirmation required')
    by_key={m['row_key']:m for m in current['matches']}; actions=[]; used=set(); keys=set()
    if not isinstance(payload['selections'],list) or len(payload['selections'])>500: raise ValueError('invalid selections')
    for selection in payload['selections']:
        key=selection['row_key']; m=by_key[key]; r=m['row']; action=selection['action']; jid=selection.get('journal_id')
        if key in keys or not m['eligible']: raise ValueError('duplicate or ineligible row selection')
        keys.add(key)
        if (action=='import' and m['status']=='missing') or (action=='import_distinct' and m['allow_distinct']):
            jid='statement:'+key
        elif action in ('link','correct') and m['status'] in ('candidate','ambiguous','discrepancy','review'):
            c=next((c for c in m['candidates'] if c['id']==jid and not c['linked']),None)
            if not c or (action=='link' and not c['exact']) or (action=='correct' and (c['exact'] or r['kind']!='expense')): raise ValueError('incompatible candidate')
            # Never mutate historical, activation-day, future or cancelled rows.
            ledger=restore(snapshot).ledger; d=date.fromisoformat(r['date'])
            if d<=max(ledger.activated_at,instant(next((a['opened_at'] for a in snapshot['accounts'] if a['account_id']==account and a.get('opened_at')),ledger.activated_at))).astimezone(TZ).date() or d>(now or datetime.now(TZ)).astimezone(TZ).date(): raise ValueError('invalid movement date')
        else: raise ValueError('ineligible action')
        if jid in used: raise ValueError('journal already selected')
        used.add(jid)
        actions.append(dict(row_key=key,row=r,action=action,journal_id=jid,at=datetime.combine(date.fromisoformat(r['date']),time.min,TZ).isoformat(),correction_id=str(uuid5(NAMESPACE_URL,'billulleitor:'+account+':'+key))))
    if not actions: raise ValueError('no selections')
    return dict(p_expected=snapshot,p_history=history,p_account=account,p_actions=actions)
