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

from app.gmail_push import router as gmail_push_router
app.include_router(gmail_push_router)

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
    from app.gmail_sync import public_status
    return encode({'initialized':True,'activated_at':snapshot['profile']['activated_at'],'summary':restore(snapshot).ledger.summary(),'accounts':[{'id':a['account_id'],'institution':a['institution'],'kind':a['kind'],'archived_at':a.get('archived_at')} for a in snapshot['accounts'] if a['kind'] in ('asset','liability')],'pending_reviews':sum(e['status']=='review' for e in snapshot['events']),'gmail_sync':public_status(store.owner,store.url)})

@app.get('/api/status')
def status(store=Depends(owner_store)):
    try: return load_status(store)
    except (RuntimeError,requests.RequestException,ValueError): raise HTTPException(503,'Unable to load financial profile') from None

@app.post('/api/setup/preview')
def preview(payload:dict,store=Depends(owner_store)):
    try:
        cfg,summary=prepare(payload)
        return encode({'activated_at':cfg['activated_at'],'summary':summary})
    except ValueError as exc: raise HTTPException(422, str(exc) if str(exc).startswith('Terminación duplicada') else 'Configuración inválida: revisa importes, fechas, terminaciones y cuentas de pago') from None
    except (TypeError,KeyError,AttributeError,DecimalException): raise HTTPException(422,'Configuración inicial inválida') from None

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
        active_ids={c['id'] for c in cards}
        summaries=[summarize_statement(s,today) for s in statements if s['account_id'] in active_ids]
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

@app.post('/api/billing/initial-pending')
def save_initial_pending(payload:dict,store=Depends(owner_store)):
    from app.billing_cycles import prepare_initial_pending
    try: data=prepare_initial_pending(payload)
    except (ValueError,TypeError,KeyError,DecimalException): raise HTTPException(422,'Importe pendiente inválido') from None
    try: store.rpc('finance_save_initial_pending',**data)
    except (RuntimeError,requests.RequestException): raise HTTPException(409,'No se pudo confirmar: verifica el corte y el importe original') from None
    return {'saved':True}

@app.get('/api/yields')
def yields(store=Depends(owner_store)):
    from app.yield_management import overview
    try:
        snapshot=store.snapshot()
        balances=restore(snapshot).ledger.summary()['balances']
        return overview(snapshot['accounts'],balances,store.rpc('finance_yield_rates_list'))
    except (RuntimeError,requests.RequestException,ValueError,DecimalException,KeyError):
        raise HTTPException(503,'Unable to load yield projections') from None

def write_yield(payload,store,correct=False):
    from app.yield_management import prepare_schedule
    from app.supabase_store import RPCError
    try: data=prepare_schedule(payload)
    except (ValueError,TypeError,KeyError,AttributeError,DecimalException): raise HTTPException(422,'Configuración inválida: revisa fecha, límites y tasas') from None
    try: store.rpc('finance_correct_yield_rate' if correct else 'finance_save_yield_rate',**data)
    except RPCError as exc:
        if exc.code=='23505': raise HTTPException(409,'Ya existe una tasa para esta cuenta y fecha. Edita la tasa existente desde el historial.') from None
        if exc.code=='P0002' and correct: raise HTTPException(404,'La tasa ya no existe. Recarga el historial.') from None
        if exc.code in ('P0001','23514','22003','22007','22P02'): raise HTTPException(422,'Supabase rechazó la configuración. Revisa la cuenta, fecha y tramos.') from None
        raise HTTPException(503,'No se pudo confirmar el guardado. Recarga el historial antes de reintentar.') from None
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudo confirmar el guardado. Recarga el historial antes de reintentar.') from None
    return {'saved':True}

@app.post('/api/yields')
def save_yield(payload:dict,store=Depends(owner_store)):
    return write_yield(payload,store)

@app.post('/api/yields/correct')
def correct_yield(payload:dict,store=Depends(owner_store)):
    return write_yield(payload,store,correct=True)


def reconciliation_context(store):
    return store.snapshot(),store.rpc('finance_yield_rates_list'),store.rpc('finance_yield_checkpoints')

@app.post('/api/yields/reconciliation/preview')
def yield_reconciliation_preview(payload:dict,store=Depends(owner_store)):
    from app.yield_reconciliation import preview as reconcile_preview
    try:
        snapshot,rates,checkpoints=reconciliation_context(store)
        return reconcile_preview(snapshot,rates,checkpoints,payload['account_id'],payload['through'])
    except (ValueError,TypeError,KeyError,DecimalException): raise HTTPException(422,'No se puede estimar ese periodo; revisa fecha, tasas y conciliaciones anteriores') from None
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudo consultar la conciliación') from None

@app.post('/api/yields/reconciliation/confirm')
def yield_reconciliation_confirm(payload:dict,store=Depends(owner_store)):
    from app.yield_reconciliation import confirmation
    from app.supabase_store import RPCError
    try:
        data=confirmation(payload,*reconciliation_context(store))
        store.rpc('finance_reconcile_yield',**data)
    except (ValueError,TypeError,KeyError,DecimalException): raise HTTPException(422,'La diferencia debe coincidir con el rendimiento confirmado; verifica movimientos y periodo') from None
    except RPCError as exc:
        if exc.code=='40001': raise HTTPException(409,'Cambió el estado financiero; genera otra vista previa') from None
        raise HTTPException(503,'No se pudo confirmar el guardado; recarga antes de reintentar') from None
    except RuntimeError as exc:
        if str(exc)=='stale preview': raise HTTPException(409,'Cambió el estado financiero; genera otra vista previa') from None
        raise HTTPException(503,'No se pudo confirmar el guardado; recarga antes de reintentar') from None
    except requests.RequestException: raise HTTPException(503,'No se pudo confirmar el guardado; recarga antes de reintentar') from None
    return {'saved':True}

@app.get('/api/dashboard')
def dashboard_data(store=Depends(owner_store)):
    from app.dashboard import dashboard
    try:
        snapshot=store.snapshot()
        if not snapshot['profile']:
            raise HTTPException(409,'Perfil no inicializado')
        ledger=restore(snapshot).ledger
        result=dashboard(ledger)
        from app.categories import merchant_alias
        metadata=store.rpc('finance_category_metadata')
        for row in result['activity']:
            row['display_name']=merchant_alias(ledger.journals[row['id']],metadata)
        return result
    except (RuntimeError,requests.RequestException,ValueError,DecimalException,KeyError):
        raise HTTPException(503,'No se pudo cargar el historial financiero') from None

@app.get('/api/transactions')
def transaction_history(query:str='', kind:str='', account:str='', start:str='', end:str='', page:int=1, limit:int=25, category:str='', store=Depends(owner_store)):
    from app.transactions import transactions
    try:
        snapshot=store.snapshot()
        if not snapshot['profile']: raise HTTPException(409,'Perfil no inicializado')
        ledger=restore(snapshot).ledger
    except (RuntimeError,requests.RequestException,ValueError,DecimalException,KeyError):
        raise HTTPException(503,'No se pudo recuperar el historial') from None
    try:
        from app.categories import classification_map
        metadata=store.rpc("finance_category_metadata")
        return transactions(ledger,query=query,kind=kind,account=account,start=start,end=end,page=page,limit=limit,classifications=classification_map(ledger,metadata),category=category)
    except ValueError:
        raise HTTPException(422,'Filtros o fechas inválidos') from None
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudieron cargar las categorías') from None

@app.post('/api/transactions/manual')
def manual_transaction(payload:dict,store=Depends(owner_store)):
    from app.manual_transactions import prepare_manual
    from app.supabase_store import RPCError
    try:
        snapshot=store.snapshot()
        if not snapshot['profile']: raise HTTPException(409,'Perfil no inicializado')
        data=prepare_manual(payload,restore(snapshot).ledger)
    except (ValueError,TypeError,KeyError,AttributeError,DecimalException):
        raise HTTPException(422,'Movimiento inválido: revisa importe, fecha de activación, descripción y cuentas de origen/destino') from None
    except (RuntimeError,requests.RequestException):
        raise HTTPException(503,'No se pudo consultar el perfil') from None
    try:
        jid=store.rpc('finance_post_manual',**data)
    except RPCError as exc:
        if exc.code in ('23505','P0001','40001'):
            raise HTTPException(409,'Conflicto: revisa movimientos existentes, periodos conciliados y cuenta de pago antes de continuar') from None
        raise HTTPException(503,'No se pudo confirmar el guardado. Reintenta sin cambiar los datos.') from None
    except (RuntimeError,requests.RequestException):
        raise HTTPException(503,'No se pudo confirmar el guardado. Reintenta sin cambiar los datos.') from None
    return {'journal_id':jid}


@app.get('/api/categories')
def categories(store=Depends(owner_store)):
    try: return store.rpc('finance_category_metadata')
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudieron cargar las categorías') from None

@app.post('/api/categories')
def category_write(payload:dict,store=Depends(owner_store)):
    from app.categories import validate_category,validate_rule
    from app.supabase_store import RPCError
    try:
        action=payload.get('action')
        if action=='create': name='finance_create_category'; data=validate_category(payload)
        elif action=='rule': name='finance_create_category_rule'; data=validate_rule(payload)
        elif action in ('edit_category','edit_rule'):
            if type(payload.get('id')) is not int or payload['id'] <= 0: raise ValueError()
            if action=='edit_category':
                name='finance_edit_category'; data=validate_category(payload)
            else:
                name='finance_edit_category_rule'; data=validate_rule(payload)
            data['p_id']=payload['id']
        elif action=='remove_rule':
            if type(payload.get('id')) is not int: raise ValueError()
            name='finance_remove_category_rule'; data={'p_id':payload['id']}
        elif action=='assign':
            cid=payload.get('category_id'); auto=payload.get('auto',False); jid=payload.get('journal_id')
            if type(auto) is not bool or (cid is not None and type(cid) is not int) or not isinstance(jid,str) or not jid: raise ValueError()
            name='finance_assign_category'; data={'p_journal':jid,'p_category':cid,'p_auto':auto}
        else: raise ValueError()
        if action in ('rule','edit_rule') and 'display_name' in payload:
            alias=payload['display_name']
            if not isinstance(alias,str) or len(alias.strip())>80: raise ValueError()
            data['p_display_name']=alias.strip() or None
            name += '_alias'
    except (ValueError,TypeError,AttributeError,KeyError): raise HTTPException(422,'Configuración de categoría inválida') from None
    try: store.rpc(name,**data)
    except RPCError as exc:
        if exc.code=='23505': raise HTTPException(409,'Ya existe esta categoría o regla') from None
        if exc.code in ('23503','23514','P0001'): raise HTTPException(422,'Categoría o movimiento incompatible') from None
        raise HTTPException(503,'No se pudo confirmar el guardado') from None
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudo confirmar el guardado') from None
    return {'saved':True}

@app.get('/api/review')
def email_review(store=Depends(owner_store)):
    """Only the authenticated owner's pending parsed evidence; no Gmail credentials."""
    try:
        rows=store.snapshot()['events']
        return {'items':[{'message_id':e['message_id'],'bank':e['bank'],'reason':e['reason'],'parser_reason':e['evidence'].get('reason'),'transaction':e['evidence'].get('transaction')} for e in rows if e['status']=='review']}
    except (RuntimeError,requests.RequestException,ValueError,KeyError):
        raise HTTPException(503,'No se pudo cargar la revisión') from None

@app.get('/api/reconciliation')
def reconciliation_state(store=Depends(owner_store)):
    from app.reconciliation import context_view
    try:
        return context_view(store.snapshot(),store.rpc('finance_reconciliation_history'))
    except (RuntimeError,requests.RequestException,ValueError,KeyError,DecimalException):
        raise HTTPException(503,'No se pudo consultar la conciliación') from None

@app.post('/api/reconciliation')
def reconciliation_write(payload:dict,store=Depends(owner_store)):
    from app.reconciliation import command
    from app.supabase_store import RPCError
    try:
        data=command(payload,store.snapshot())
        return store.rpc('finance_reconciliation_write',**data)
    except RPCError as exc:
        if exc.code in ('40001','P0001','23505','23503','23514'):
            raise HTTPException(409,'Conflicto: revisa el movimiento, saldo, referencia y periodos conciliados') from None
        raise HTTPException(503,'Resultado incierto; actualiza y revisa el historial antes de repetir') from None
    except (ValueError,TypeError,KeyError,AttributeError,DecimalException):
        raise HTTPException(422,'Datos inválidos: revisa importe, fecha, cuentas, confirmación y motivo') from None
    except RuntimeError as exc:
        if str(exc)=='stale preview': raise HTTPException(409,'Cambió el ledger; vuelve a abrir el formulario') from None
        raise HTTPException(503,'Resultado incierto; revisa el historial antes de repetir') from None
    except requests.RequestException:
        raise HTTPException(503,'Resultado incierto; revisa el historial antes de repetir') from None

from fastapi import Request
@app.post('/api/statements/preview')
async def statement_preview(request:Request, account:str, store=Depends(owner_store)):
    from app.statement_import import read_pdf, PDFProcessingError, PDFInputError
    from app.document_reconciliation import preview
    from starlette.concurrency import run_in_threadpool
    try:
        snapshot=store.snapshot()
        ledger=restore(snapshot).ledger
        card=ledger.accounts[account]
        if card.kind!='liability' or card.institution.lower() not in ('nu','santander'): raise ValueError()
        data=bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data)>10*1024*1024: raise HTTPException(413,'PDF demasiado grande')
        result=await run_in_threadpool(read_pdf,bytes(data),card.institution)
        result.update(preview(snapshot,store.rpc('finance_statement_history'),account,result['rows']))
        return result
    except PDFInputError as exc: raise HTTPException(422,str(exc)) from None
    except PDFProcessingError as exc: raise HTTPException(503,str(exc)) from None
    except (ValueError,KeyError,TypeError,AttributeError,DecimalException): raise HTTPException(422,'Documento o tarjeta inválidos; revisa fechas, formato y tamaño') from None
    except (OSError,RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudo consultar el historial o procesar el documento') from None

@app.post('/api/statements/match')
def statement_match(payload:dict,store=Depends(owner_store)):
    from app.document_reconciliation import preview
    try: return preview(store.snapshot(),store.rpc('finance_statement_history'),payload['account'],payload['rows'])
    except (ValueError,KeyError,TypeError,AttributeError,DecimalException): raise HTTPException(422,'Movimientos inválidos') from None
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudo consultar el historial') from None

@app.get('/api/statements/history')
def statement_history(account:str,store=Depends(owner_store)):
    try:
        ledger=restore(store.snapshot()).ledger
        if account not in ledger.accounts or ledger.accounts[account].kind!='liability': raise ValueError()
        return {'items':[x for x in store.rpc('finance_statement_history') if x['account_id']==account]}
    except (ValueError,KeyError,TypeError): raise HTTPException(422,'Tarjeta inválida') from None
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudo cargar el historial documental') from None

@app.post('/api/statements/confirm')
def statement_confirm(payload:dict,store=Depends(owner_store)):
    from app.document_reconciliation import prepare_confirmation
    from app.supabase_store import RPCError
    try:
        data=prepare_confirmation(payload,store.snapshot(),store.rpc('finance_statement_history'))
        return store.rpc('finance_statement_confirm',**data)
    except RPCError as exc:
        if exc.code in ('40001','23505','23503','23514','P0001'): raise HTTPException(409,'Conflicto contable: vuelve a cotejar y revisa el historial') from None
        raise HTTPException(503,'Resultado incierto: vuelve a cotejar y revisa el historial antes de repetir') from None
    except (ValueError,KeyError,TypeError,AttributeError,DecimalException): raise HTTPException(422,'Selección inválida o incompatible') from None
    except RuntimeError as exc:
        if str(exc)=='stale preview': raise HTTPException(409,'El historial cambió; vuelve a cotejar los registros') from None
        raise HTTPException(503,'Resultado incierto: revisa el historial antes de repetir') from None
    except requests.RequestException: raise HTTPException(503,'Resultado incierto: revisa el historial antes de repetir') from None

@app.get('/api/settings')
def settings_view(store=Depends(owner_store)):
    try: return store.rpc('finance_settings_view')
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudo cargar la configuración') from None

@app.post('/api/settings/account')
def settings_account(payload:dict,store=Depends(owner_store)):
    from app.settings import account_payload
    try: data=account_payload(payload,store.snapshot())
    except ValueError as exc:
        known={'La cuenta ya existe o no se encontró','No se puede cambiar el tipo o institución de una cuenta existente','La edición no modifica saldos','Fecha de apertura fuera del periodo activo','Reactiva la cuenta antes de editarla','La cuenta de pago está archivada','Terminación duplicada en cuentas de la misma institución y tipo'}
        raise HTTPException(422,str(exc) if str(exc) in known else 'Cuenta inválida: verifica terminaciones únicas, nombre, saldo y fecha de apertura') from None
    except (TypeError,KeyError,DecimalException): raise HTTPException(422,'Cuenta inválida: verifica los campos') from None
    except (RuntimeError,requests.RequestException): raise HTTPException(503,'No se pudo consultar la cuenta') from None
    try: store.rpc('finance_settings_account',**data)
    except (RuntimeError,requests.RequestException): raise HTTPException(409,'No se confirmó el cambio; recarga antes de volver a intentar') from None
    return {'saved':True}

@app.post('/api/settings/identification')
def settings_identification(payload:dict,store=Depends(owner_store)):
    from app.settings import identification
    try: data=identification(payload)
    except (ValueError,TypeError,KeyError): raise HTTPException(422,'Revisa los nombres y completa los tres campos de cada regla') from None
    try: store.rpc('finance_settings_identification',p_data=data)
    except (RuntimeError,requests.RequestException): raise HTTPException(409,'No se confirmó la configuración; recarga antes de reintentar') from None
    return {'saved':True}

@app.post('/api/settings/archive')
def settings_archive(payload:dict,store=Depends(owner_store)):
    if set(payload)!={'id','archive'} or not isinstance(payload['id'],str) or type(payload['archive']) is not bool:
        raise HTTPException(422,'Solicitud inválida')
    try:
        snapshot=store.snapshot()
        ledger=restore(snapshot).ledger
        aid=payload['id']; account=ledger.accounts.get(aid)
        if account is None: raise HTTPException(404,'Cuenta no encontrada')
        if payload['archive'] and ledger.balance(aid)!=0: raise HTTPException(422,'La cuenta debe tener saldo o deuda cero para archivarse')
        if payload['archive'] and any(a.payment_account==aid and not a.archived_at for a in ledger.accounts.values()): raise HTTPException(422,'Primero cambia la cuenta de pago de las tarjetas activas')
        if not payload['archive'] and account.payment_account and ledger.accounts[account.payment_account].archived_at: raise HTTPException(422,'Reactiva primero la cuenta de pago')
        store.rpc('finance_settings_archive',p_id=aid,p_archive=payload['archive'],p_expected=snapshot)
    except (RuntimeError,requests.RequestException): raise HTTPException(409,'No se confirmó el cambio; recarga antes de reintentar') from None
    return {'saved':True}
