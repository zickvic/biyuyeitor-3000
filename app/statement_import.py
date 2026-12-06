"""Read-only statement proposals. No PDF or extracted text retained."""
import os, re, shutil, subprocess, tempfile
from pathlib import Path
from datetime import date
from decimal import Decimal
from app.transactions import normalize
from app.dashboard import TZ

MONTHS=dict(zip('ene feb mar abr may jun jul ago sep oct nov dic'.split(),range(1,13)))
DATE=r'(\d{1,2})[\s-]+([a-zA-Z]{3})[\s-]+(\d{4})'
AMOUNT=r'\$\s*([\d,]+\.\d{2})'
def day(s):
    m=re.search(DATE,s,re.I)
    if not m: raise ValueError('Fecha no reconocida')
    d,mo,y=m.groups(); return date(int(y),MONTHS[mo.lower()],int(d)).isoformat()
def extract(text, bank):
    lines=text.splitlines(); text=normalize(text); warnings=[]
    def field(label, pattern):
        m=re.search(label+r'[^\n]*?(?:\n\s*)?'+pattern,text,re.I)
        return m.group(1) if m else ''
    period=re.search(r'periodo:\s*(?:del\s*)?('+DATE+r')\s+al\s+('+DATE+r')',text)
    cutoff=day(period.group(5)) if period else ''
    m=re.search(r'fecha de corte[^\n]*?('+DATE+r')',text)
    if m: cutoff=day(m.group(1))
    m=re.search(r'fecha limite de pago[^\n]*?('+DATE+r')',text)
    due=day(m.group(1)) if m else ''
    pay=field(r'pago para no generar intereses[^\d$]*\d?',AMOUNT)
    if not pay: pay=field(r'pago para\s*',AMOUNT)
    limit=field(r'limite de credito',AMOUNT); available=field(r'credito disponible\s*:?' ,AMOUNT)
    total=field(r'saldo deudor total\d*',AMOUNT)
    def dec(s): return Decimal(s.replace(',',''))
    balance=total
    if limit and available:
        derived=dec(limit)-dec(available)
        if derived>=0 and (not total or dec(total)!=derived):
            warnings.append('Saldo deudor ausente o discrepante: propuesta calculada como límite menos crédito disponible. Verifica contra el PDF.')
            balance=str(derived)
    rows=[]
    for line in lines:
        m=re.match(r'\s*('+DATE+r')\s+('+DATE+r')\s+(.+?)\s+([+-])\s*'+AMOUNT+r'\s*$',line,re.I)
        if not m: continue
        op,posted,desc,sign,amount=m.group(1,5,9,10,11)
        kind='expense' if sign=='+' else ('card_payment' if 'pago' in normalize(desc) else 'credit_review')
        rows.append(dict(date=day(op),posted_date=day(posted),description=re.split(r'\|\s*rfc:',desc,maxsplit=1,flags=re.I)[0].strip(),amount=str(dec(amount)),kind=kind))
    if not rows: warnings.append('No se reconocieron movimientos individuales. No implica ausencia de compras; captura filas manualmente.')
    warnings.append('Extracción preliminar: verifica fechas, importes y totalidad de movimientos contra el documento. No se importa nada hasta confirmar el cotejo.')
    return dict(cutoff_date=cutoff,due_date=due,statement_balance=balance.replace(',',''),interest_free_payment=pay.replace(',',''),rows=rows,warnings=warnings)

class PDFInputError(ValueError):
    pass


class PDFProcessingError(RuntimeError):
    pass


def executable(name):
    configured=os.getenv(name.upper()+'_PATH')
    candidates=[configured] if configured else [shutil.which(name)]
    if not configured and name=='tesseract' and os.name=='nt':
        candidates += [str(Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Tesseract-OCR'/'tesseract.exe')]
    for candidate in candidates:
        if candidate and Path(candidate).is_file(): return str(Path(candidate).resolve())
    raise PDFProcessingError(f'No se encontró {name}. Instálalo o configura {name.upper()}_PATH.')


def read_pdf(data,bank):
    if not data.startswith(b'%PDF-') or len(data)>10*1024*1024: raise PDFInputError('PDF inválido o superior a 10 MiB.')
    def run(args):
        name=args[0]
        try:
            return subprocess.run([executable(name),*args[1:]],check=True,capture_output=True,timeout=35).stdout.decode('utf-8','replace')
        except subprocess.TimeoutExpired:
            raise PDFProcessingError(f'{name}: tiempo de procesamiento excedido.') from None
        except subprocess.CalledProcessError as exc:
            if b'password' in (exc.stderr or b'').lower():
                raise PDFInputError('El PDF está protegido con contraseña.') from None
            detail=' Verifica el idioma spa y el directorio tessdata.' if name=='tesseract' else ' Verifica que el PDF no esté protegido o dañado.'
            raise PDFProcessingError(f'{name}: ejecución fallida.'+detail) from None
        except OSError:
            raise PDFProcessingError(f'{name}: no se pudo iniciar el ejecutable.') from None
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/'input.pdf'; p.write_bytes(data)
        info=run(['pdfinfo',str(p)])
        page_match=re.search(r'Pages:\s*(\d+)',info)
        if not page_match: raise PDFInputError('No se pudo identificar el número de páginas.')
        pages=int(page_match.group(1))
        if not 1<=pages<=12: raise PDFInputError('El documento supera el límite de 12 páginas.')
        text=run(['pdftotext','-layout',str(p),'-'])
        if len(text.strip())<100:
            parts=[]
            for page in ([2] if bank.lower()=='santander' and pages>=2 else [1]):
                target=Path(tmp)/'page'
                run(['pdftoppm','-f',str(page),'-l',str(page),'-r','180','-singlefile','-png',str(p),str(target)])
                parts.append(run(['tesseract',str(target)+'.png','stdout','-l','spa','--psm','6']))
            text='\n'.join(parts)
        if not text.strip(): raise PDFInputError('No se pudo extraer texto del documento.')
        result=extract(text,bank)
        if not any(result[k] for k in ('cutoff_date','due_date','statement_balance','interest_free_payment','rows')):
            raise PDFInputError('No se reconoció la plantilla bancaria.')
        if len(parts if 'parts' in locals() else [])>0: result['warnings'].append('OCR limitado a la página de resumen. Agrega las compras manualmente para cotejarlas.')
        return result

def match_rows(rows,ledger,account):
    if account not in ledger.accounts or ledger.accounts[account].kind!='liability': raise ValueError('Tarjeta inválida')
    if len(rows)>500: raise ValueError('Demasiados movimientos')
    activation=ledger.activated_at.astimezone(TZ).date(); result=[]
    for row in rows:
        d=date.fromisoformat(row['date']); amount=Decimal(row['amount']); kind=row['kind']; candidates=[]
        if not amount.is_finite() or amount<=0 or amount!=amount.quantize(Decimal('.01')): raise ValueError('Importe inválido')
        if kind not in ('expense','card_payment','credit_review'): raise ValueError('Tipo inválido')
        for j in ledger.journals.values():
            if j.kind!=kind: continue
            jd=j.at.astimezone(TZ).date(); distance=abs((jd-d).days)
            if distance>3: continue
            if not any(e.account==account and (e.credit if kind=='expense' else e.debit)==amount for e in j.entries): continue
            candidates.append(dict(id=j.id,description=j.description,date=jd.isoformat(),distance=distance))
        status='historical' if d<activation else 'review' if d==activation or kind!='expense' else 'candidate' if candidates else 'missing'
        result.append(dict(row=row,status=status,candidates=sorted(candidates,key=lambda c:c['distance'])))
    from collections import Counter
    counts=Counter(c['id'] for r in result for c in r['candidates'])
    for r in result:
        if r['status']=='candidate' and (len(r['candidates'])!=1 or counts[r['candidates'][0]['id']]>1): r['status']='ambiguous'
    return result
