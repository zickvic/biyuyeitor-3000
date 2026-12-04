import argparse
import json
from app.gmail_auth import connect
from app.gmail import preview

def main():
    parser = argparse.ArgumentParser(description='Billulleitor 3000 Gmail read-only preview')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('login')
    p = sub.add_parser('preview')
    p.add_argument('--limit', type=int, default=5, choices=range(1,101), metavar='1-100')
    p.add_argument('--body', action='store_true')
    p.add_argument('--all-senders', action='store_true')
    args = parser.parse_args()
    service = connect(interactive=args.command=='login')
    if args.command=='login':
        print('Gmail authorization OK (dedicated mailbox, read-only)')
    else:
        print(json.dumps(preview(service,args.limit,args.body,args.all_senders), ensure_ascii=True, indent=2))

if __name__ == '__main__': main()
