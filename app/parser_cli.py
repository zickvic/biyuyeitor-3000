import argparse
import json
from pathlib import Path
from app.bank_parsers import parse_message
from app.config import get_settings


def main():
    p=argparse.ArgumentParser(description='Offline bank parser preview; no ledger writes')
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument('--input',type=Path)
    source.add_argument('--gmail',action='store_true')
    p.add_argument('--limit',type=int,choices=range(1,101),default=10)
    args=p.parse_args()
    if args.gmail:
        from app.gmail_auth import connect
        from app.gmail import preview
        messages=preview(connect(interactive=False),args.limit,True)
    else:
        messages=json.loads(args.input.read_text(encoding='utf-8-sig'))
    if not isinstance(messages,list): p.error('Expected JSON array')
    print(json.dumps([parse_message(m,str(get_settings().timezone)) for m in messages],indent=2,ensure_ascii=True))

if __name__=='__main__': main()
