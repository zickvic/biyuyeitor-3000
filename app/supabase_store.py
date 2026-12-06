"""Server-only PostgREST RPC adapter; never use credentials in a browser."""
import os
from uuid import UUID
from urllib.parse import urlsplit
import requests
from dotenv import load_dotenv
from app.ledger import Account, Ledger, Journal, Entry, instant, money
from app.transaction_resolver import Resolver

class RPCError(RuntimeError):
    def __init__(self, name, status, code=None):
        super().__init__(f'Supabase RPC {name} failed (HTTP {status}); inspect SQL logs locally')
        self.status = status
        self.code = code

class Store:
    def __init__(self, url, key, owner, session=None):
        u=urlsplit(url)
        if u.scheme!='https' or not u.hostname or not u.hostname.endswith('.supabase.co') or u.path not in ('','/') or u.query or u.fragment or u.username or u.password or u.port:
            raise ValueError('expected hosted Supabase HTTPS project URL')
        if not key or key.startswith('sb_publishable_'): raise ValueError('server secret required')
        self.url=url.rstrip('/'); self.owner=str(UUID(owner)); self.session=session or requests.Session()
        self.headers={'apikey':key,'Content-Type':'application/json'}
        if not key.startswith('sb_secret_'): self.headers['Authorization']='Bearer '+key
    @classmethod
    def from_env(cls):
        load_dotenv(override=False)
        return cls(os.environ['SUPABASE_URL'],os.environ['SUPABASE_SECRET_KEY'],os.environ['SUPABASE_USER_ID'])
    def rpc(self, name, **kwargs):
        r=self.session.post(self.url+'/rest/v1/rpc/'+name,headers=self.headers,json=dict(p_owner=self.owner,**kwargs),timeout=30,allow_redirects=False)
        if not 200<=r.status_code<300:
            try:
                body = r.json()
                code = body.get('code') if isinstance(body, dict) else None
            except (ValueError, AttributeError):
                code = None
            raise RPCError(name, r.status_code, code)
        return r.json() if r.content else None
    def snapshot(self): return self.rpc('finance_snapshot')
    def initialize(self, config):
        Ledger([Account(**a) for a in config['accounts']],config['activated_at'])
        self.rpc('finance_initialize',p_at=config['activated_at'],p_accounts=config['accounts'])
    def apply(self, snapshot, events):
        if events: self.rpc('finance_apply_batch',p_expected=snapshot,p_events=events)

def restore(snapshot, income_rules=(), own_names=()):
    if not snapshot['profile']: raise ValueError('profile not initialized')
    ledger=Ledger([Account(id=a['account_id'],institution=a['institution'],kind=a['kind'],last4=tuple(a['last4']),payment_account=a['payment_account'],opened_at=a.get('opened_at'),archived_at=a.get('archived_at')) for a in snapshot['accounts'] if a['kind'] in ('asset','liability')],snapshot['profile']['activated_at'])
    corrections=snapshot.get('corrections',[])
    inactive={c['original'] for c in corrections}
    reversals={c['reversal'] for c in corrections}
    entries={}
    for e in snapshot['entries']:
        entries.setdefault(e['journal_id'],[]).append((e['line_no'],Entry(e['account_id'],money(e['debit']),money(e['credit']))))
    for j in snapshot['journals']:
        if j['journal_id'] in inactive or j['journal_id'] in reversals: continue
        ledger._post(Journal(j['journal_id'],j['kind'],instant(j['occurred_at']),tuple(e for _,e in sorted(entries[j['journal_id']])),j['description']))
    resolver=Resolver(ledger,income_rules,own_names)
    resolver.inactive_journals=inactive
    for e in snapshot['events']:
        resolver.evidence[e['message_id']]=e['evidence']
        if e['status'] in ('discarded','historical'): resolver.terminal[e['message_id']]=(e['status'],e['reason'])
        if e['status']=='posted': ledger.sources[e['message_id']]=e['journal_id']
    for r in snapshot['references']:
        candidates=[(mid,row['transaction']) for mid,row in resolver.evidence.items() if ledger.sources.get(mid)==r['journal_id'] and row['bank']==r['bank'] and (row.get('transaction') or {}).get('reference')==r['reference'] and row['transaction']['kind']==r['operation_kind']]
        if not candidates: raise ValueError('missing reference evidence')
        mid,t=candidates[0]
        resolver.references[(r['bank'],r['operation_kind'],r['reference'])]=(mid,tuple(t.get(k) for k in ('amount','currency','source_last4','destination_last4','origin_institution','destination_institution','occurred_at')))
    return resolver

def plan(snapshot, rows, income_rules=(), own_names=(), guard=None):
    resolver=restore(snapshot,income_rules,own_names)
    old={e['message_id']:e for e in snapshot['events']}
    results=resolver.resolve(rows, guard=guard)
    events=[]
    for r in results:
        mid=r['message_id']; previous=old.get(mid)
        if previous and previous['status'] in ('posted','historical','discarded'): continue
        if previous and previous['status']==r['status'] and previous['reason']==r['reason']: continue
        evidence=resolver.evidence[mid]; t=evidence.get('transaction') or {}
        e=dict(r,bank=evidence.get('bank'),evidence=evidence)
        if r['status']=='posted':
            j=resolver.ledger.journals[r['journal_id']]; d,c=j.entries
            e['journal']=dict(id=j.id,kind=j.kind,at=j.at.isoformat(),debit=d.account,credit=c.account,amount=str(d.debit),description=j.description)
            e['reference']=t.get('reference'); e['operation_kind']=t['kind'] if e['reference'] else None
        events.append(e)
    return events,results,resolver.ledger.summary()
