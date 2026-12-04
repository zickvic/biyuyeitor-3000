import argparse
import json
from pathlib import Path
from app.bank_parsers import parse_message
from app.ledger import Account, Ledger
from app.transaction_resolver import Resolver


def main():
    p=argparse.ArgumentParser(description='Offline ledger simulation; no persistence')
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--accounts',type=Path,required=True)
    args=p.parse_args()
    config=json.loads(args.accounts.read_text(encoding='utf-8-sig'))
    ledger=Ledger([Account(**a) for a in config['accounts']],config['activated_at'])
    resolver=Resolver(ledger,config.get('income_rules',[]),config.get('own_names',[]))
    messages=json.loads(args.input.read_text(encoding='utf-8-sig'))
    results=resolver.resolve([parse_message(m) for m in messages])
    print(json.dumps(dict(results=results,summary=ledger.summary()),default=str,indent=2))

if __name__=='__main__': main()
