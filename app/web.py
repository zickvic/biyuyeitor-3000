"""Local web API. Derive owner exclusively from a validated Supabase access token."""
import os
from uuid import UUID
from decimal import DecimalException
from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
import requests
from dotenv import load_dotenv
from app.supabase_store import Store, restore
from app.financial_setup import prepare

load_dotenv(override=False)
from inspect import signature
telemetry_options = {'telemetry': {'tracing': False, 'metrics': False, 'logs': False, 'operation_spans': False, 'auto_configure': False}} if 'telemetry' in signature(FastAPI).parameters else {}
app = FastAPI(**telemetry_options, title='Billulleitor 3000', docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=['http://localhost:5173','http://127.0.0.1:5173'], allow_methods=['GET','POST'], allow_headers=['Authorization','Content-Type'])

def owner_store(authorization: str = Header(default='')):
    if not authorization.startswith('Bearer ') or not authorization[7:].strip():
        raise HTTPException(401,'Sign in required')
    try:
        allowed={str(UUID(s.strip())) for s in os.environ['WEB_ALLOWED_USER_IDS'].split(',') if s.strip()}
        # Store validates the configured HTTPS host before sending credentials.
        if not allowed: raise ValueError('missing allowlist')
        store=Store(os.environ['SUPABASE_URL'],os.environ['SUPABASE_SECRET_KEY'],next(iter(allowed)))
        key=os.environ['SUPABASE_PUBLISHABLE_KEY']
        r=requests.get(store.url+'/auth/v1/user',headers={'apikey':key,'Authorization':authorization},timeout=10,allow_redirects=False)
        if r.status_code in (400,401,403): raise HTTPException(401,'Session expired or invalid')
        if r.status_code!=200: raise HTTPException(503,'Authentication service unavailable')
        uid=str(UUID(r.json()['id']))
        if uid not in allowed: raise HTTPException(403,'Account not authorized')
        return Store(store.url,os.environ['SUPABASE_SECRET_KEY'],uid)
    except (KeyError,ValueError,TypeError,requests.RequestException):
        raise HTTPException(503,'Authentication configuration or service unavailable') from None

def encode(value):
    from decimal import Decimal
    return jsonable_encoder(value,custom_encoder={Decimal:str})

def load_status(store):
    snapshot=store.snapshot()
    if not snapshot['profile']: return {'initialized':False}
    return encode({'initialized':True,'activated_at':snapshot['profile']['activated_at'],'summary':restore(snapshot).ledger.summary(),'accounts':[{'id':a['account_id'],'institution':a['institution'],'kind':a['kind']} for a in snapshot['accounts'] if a['kind'] in ('asset','liability')]})

@app.get('/api/status')
def status(store=Depends(owner_store)):
    try: return load_status(store)
    except (RuntimeError,requests.RequestException,ValueError): raise HTTPException(503,'Unable to load financial profile') from None

@app.post('/api/setup/preview')
def preview(payload:dict,store=Depends(owner_store)):
    try:
        cfg,summary=prepare(payload)
        return encode({'activated_at':cfg['activated_at'],'summary':summary})
    except (ValueError,TypeError,KeyError,AttributeError,DecimalException): raise HTTPException(422,'Invalid setup: check amounts, dates, aliases and payment accounts') from None

@app.post('/api/setup/initialize')
def initialize(payload:dict,store=Depends(owner_store)):
    if set(payload)!={'confirm','setup'} or payload.get('confirm')!='INITIALIZE' or not isinstance(payload.get('setup'),dict): raise HTTPException(422,'Explicit initialization confirmation required')
    checked=preview(payload['setup'],store)
    cfg,_=prepare(payload['setup'])
    try:
        if store.snapshot()['profile']: raise HTTPException(409,'Financial profile already initialized')
        store.rpc('finance_initialize_setup',p_at=cfg['activated_at'],p_accounts=cfg['accounts'],p_settings=cfg['settings'])
        return {'initialized':True,**checked}
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'Initialization could not be confirmed; reload status before retrying') from None

@app.get('/api/cards')
def cards(store=Depends(owner_store)):
    try: return store.rpc('finance_cards')
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'Unable to load cards') from None

@app.post('/api/cards')
def save_card(payload:dict,store=Depends(owner_store)):
    from app.credit_cards import prepare_card
    try: data=prepare_card(payload)
    except (ValueError,TypeError,DecimalException): raise HTTPException(422,'Invalid card configuration') from None
    try: store.rpc('finance_save_card',**data)
    except (RuntimeError,requests.RequestException): raise HTTPException(409,'Card could not be saved; check payment account and unique card endings, then reload') from None
    return {'saved':True}

@app.get('/api/billing')
def billing(store=Depends(owner_store)):
    from datetime import datetime
    from app.billing_cycles import TZ, next_cycle, summarize_statement, summarize_obligations
    try:
        today=datetime.now(TZ).date()
        statements=store.rpc('finance_billing_cycles')
        cards=store.rpc('finance_cards')
        summaries=[summarize_statement(s,today) for s in statements]
        return {'as_of':today.isoformat(),'statements':summaries,'obligations':summarize_obligations(cards,summaries), 'projections':{c['id']:next_cycle(c['cutoff_date'],c['due_date'],today) for c in cards}}
    except (RuntimeError,requests.RequestException,ValueError,DecimalException): raise HTTPException(503,'Unable to load billing cycles') from None

@app.post('/api/billing')
def save_billing(payload:dict,store=Depends(owner_store)):
    from app.billing_cycles import prepare_statement
    try: data=prepare_statement(payload)
    except (ValueError,TypeError,KeyError,DecimalException): raise HTTPException(422,'Invalid statement: check dates and amounts') from None
    try: store.rpc('finance_save_statement',**data)
    except (RuntimeError,requests.RequestException): raise HTTPException(409,'Statement could not be saved; reload before retrying') from None
    return {'saved':True}
