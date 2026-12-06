"""Authenticated mailbox wakeups, durable coalescing, and daily watch renewal."""
import argparse
import base64
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from dotenv import load_dotenv
from app import gmail_sync as sync
from app.gmail_auth import connect

router = APIRouter()
DB = Path('.local/gmail/push.sqlite3')

def config():
    if os.getenv('GMAIL_PUSH_ENABLED') != '1' or os.getenv('GMAIL_SYNC_ENABLED') != '1':
        raise sync.SyncError('push_disabled')
    names = ('GMAIL_PUSH_TOPIC','GMAIL_PUSH_SUBSCRIPTION','GMAIL_PUSH_AUDIENCE','GMAIL_PUSH_SERVICE_ACCOUNT','GMAIL_ACCOUNT')
    values = {k: os.getenv(k,'').strip() for k in names}
    if not all(values.values()):
        raise sync.SyncError('push_configuration')
    return values

def db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10)
    c.execute('PRAGMA synchronous=FULL')
    c.execute('CREATE TABLE IF NOT EXISTS wake (id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL, done INTEGER NOT NULL, last_event TEXT, expires TEXT, renewed TEXT)')
    c.execute('INSERT OR IGNORE INTO wake(id,generation,done) VALUES(1,0,0)')
    c.commit()
    return c

def verify(token, audience):
    from google.oauth2.id_token import verify_oauth2_token
    from google.auth.transport.requests import Request as GoogleRequest
    return verify_oauth2_token(token, GoogleRequest(), audience=audience)

def accept(auth, raw):
    try: cfg = config()
    except sync.SyncError: raise HTTPException(503,'Push unavailable') from None
    if not auth.startswith('Bearer ') or len(auth)>8192:
        raise HTTPException(401,'Authentication required')
    try:
        claims = verify(auth[7:], cfg['GMAIL_PUSH_AUDIENCE'])
    except ValueError: raise HTTPException(401,'Invalid identity token') from None
    except Exception: raise HTTPException(503,'Identity verification unavailable') from None
    if claims.get('email') != cfg['GMAIL_PUSH_SERVICE_ACCOUNT'] or claims.get('email_verified') is not True:
        raise HTTPException(403,'Unauthorized publisher')
    try:
        envelope = json.loads(raw)
        if envelope['subscription'] != cfg['GMAIL_PUSH_SUBSCRIPTION']:
            raise ValueError()
        payload = json.loads(base64.b64decode(envelope['message']['data'], altchars=b'-_', validate=True))
        if payload['emailAddress'].casefold()!=cfg['GMAIL_ACCOUNT'].casefold() or not str(payload['historyId']).isdigit():
            raise ValueError()
    except (ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(400,'Invalid event') from None
    # A wakeup is not a financial instruction. Every run re-scans eligible mail.
    # Persist before acknowledging. Duplicate delivery only adds another wakeup.
    with closing(db()) as c, c:
        c.execute('UPDATE wake SET generation=generation+1,last_event=? WHERE id=1',(sync.timestamp(),))

@router.post('/api/webhooks/gmail', status_code=204)
async def webhook(request: Request):
    raw=bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw)>16384: raise HTTPException(413,'Event too large')
    try: await run_in_threadpool(accept,request.headers.get('authorization',''),bytes(raw))
    except sqlite3.Error: raise HTTPException(503,'Queue unavailable') from None
    return Response(status_code=204)

def drain():
    config()
    # Separate worker lock; Gmail sync retains its own shared lock with fallback.
    with sync.exclusive(DB.with_suffix('.worker.lock')):
        with closing(db()) as c:
            generation,done=c.execute('SELECT generation,done FROM wake WHERE id=1').fetchone()
        if generation==done: return {'state':'idle'}
        result=sync.execute(sync.target_from_env(True),apply=True)
        if result['remaining']==0:
            with closing(db()) as c,c:
                c.execute('UPDATE wake SET done=max(done,?) WHERE id=1',(generation,))
        return result

def renew():
    cfg=config()
    # Serialize OAuth token updates with all imports.
    with sync.exclusive(sync.STATUS_PATH.with_suffix('.lock')):
        result=connect(interactive=False).users().watch(userId='me',body={'topicName':cfg['GMAIL_PUSH_TOPIC']}).execute(num_retries=2)
        expiration=datetime.fromtimestamp(int(result['expiration'])/1000,timezone.utc).isoformat()
        with closing(db()) as c,c:
            c.execute('UPDATE wake SET expires=?,renewed=?,generation=generation+1 WHERE id=1',(expiration,sync.timestamp()))
    return {'state':'watch_registered','expiration':expiration}

def health():
    if os.getenv('GMAIL_PUSH_ENABLED')!='1': return {'state':'disabled'}
    try:
        with closing(db()) as c:
            generation,done,event,expires,renewed=c.execute('SELECT generation,done,last_event,expires,renewed FROM wake WHERE id=1').fetchone()
        return {'state':'active' if expires and sync.instant(expires)>datetime.now(timezone.utc) else 'watch_missing_or_expired','last_event':event,'expiration':expires,'renewed':renewed,'pending':generation!=done}
    except (sqlite3.Error,OSError,ValueError): return {'state':'unavailable'}

def main():
    load_dotenv(override=False)
    p=argparse.ArgumentParser(); p.add_argument('action',choices=['drain','renew','status']); args=p.parse_args()
    try:
        result={'drain':drain,'renew':renew,'status':health}[args.action]()
        print(json.dumps(result)); return 0
    except sync.SyncError as exc:
        print(json.dumps({'state':'error','error':exc.code})); return 1
    except Exception:
        print(json.dumps({'state':'error','error':'push_runtime_failure'})); return 1

if __name__=='__main__': raise SystemExit(main())
