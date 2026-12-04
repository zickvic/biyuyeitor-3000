"""Offline fixture import only; no live Gmail or real balances in this patch."""
import argparse,json
from pathlib import Path
from app.supabase_store import Store,restore,plan
from app.bank_parsers import parse_message

def read(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def main():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='cmd',required=True)
    sub.add_parser('status')
    i=sub.add_parser('init-demo'); i.add_argument('--confirm-demo',action='store_true',required=True)
    i=sub.add_parser('import-demo'); i.add_argument('--apply',action='store_true')
    a=p.parse_args(); s=Store.from_env(); snap=s.snapshot()
    if a.cmd=='status':
        print(json.dumps(restore(snap).ledger.summary() if snap['profile'] else {'initialized':False},default=str,indent=2)); return
    cfg=read('examples/ledger_accounts.json')
    if a.cmd=='init-demo':
        if snap['profile']: raise SystemExit('Refusing to initialize existing profile')
        s.initialize(cfg); print('Demo initialized'); return
    # Only allow the known fixture account layout and activation; never import into live setup.
    expected={(x['id'],x['institution'],x['kind'],tuple(x.get('last4',[])),x.get('payment_account')) for x in cfg['accounts']}
    actual={(x['account_id'],x['institution'],x['kind'],tuple(x['last4']),x['payment_account']) for x in snap['accounts'] if x['kind'] in ('asset','liability')}
    from app.ledger import instant
    if not snap['profile'] or instant(snap['profile']['activated_at'])!=instant(cfg['activated_at']) or expected!=actual: raise SystemExit('Not the demo profile')
    events,results,summary=plan(snap,[parse_message(m) for m in read('examples/bank_messages.json')],cfg['income_rules'],cfg['own_names'])
    if a.apply: s.apply(snap,events)
    print(json.dumps(dict(mode='applied' if a.apply else 'dry_run',writes=len(events),results=results,summary=summary),default=str,indent=2))
if __name__=='__main__': main()
