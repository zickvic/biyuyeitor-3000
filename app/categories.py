"""Classification metadata, independent from double-entry accounting."""
import re
from collections import defaultdict
from decimal import Decimal
from app.transactions import normalize

KINDS={'expense','income'}
def validate_category(p):
    name=p.get('name','').strip(); kind=p.get('kind'); color=p.get('color',''); icon=p.get('icon','tag')
    if not 1<=len(name)<=60 or kind not in KINDS or not re.fullmatch(r'#[0-9a-fA-F]{6}',color) or icon not in ('tag','food','car','home','shopping','health','fun','work','other'):
        raise ValueError('invalid category')
    return dict(p_name=name,p_kind=kind,p_color=color,p_icon=icon)

def validate_rule(p):
    pattern=p.get('pattern','').strip(); cid=p.get('category_id'); priority=p.get('priority',100)
    if not 2<=len(pattern)<=120 or not isinstance(cid,int) or isinstance(cid,bool) or type(priority)!=int or not 0<=priority<=1000: raise ValueError('invalid rule')
    return dict(p_pattern=normalize(pattern),p_category=cid,p_priority=priority)

def classify(j, metadata):
    if j.kind not in KINDS: return None,'none'
    categories={c['id']:c for c in metadata['categories'] if c['kind']==j.kind}
    assignments={a['journal_id']:a['category_id'] for a in metadata['assignments']}
    if j.id in assignments:
        return categories.get(assignments[j.id]),'manual'
    for r in sorted(metadata['rules'],key=lambda r:(r['priority'],r['id'])):
        if r['category_id'] in categories and normalize(r['pattern']) in normalize(j.description): return categories[r['category_id']],'rule'
    return None,'none'

def classification_map(ledger,metadata):
    return {j.id:dict(category=c,category_source=s,display_name=merchant_alias(j,metadata)) for j in ledger.journals.values() for c,s in [classify(j,metadata)]}

def breakdown(rows):
    totals=defaultdict(Decimal)
    for r in rows:
        if r['kind'] not in KINDS: continue
        c=r.get('category'); totals[(r['kind'],c['id'] if c else None,c['name'] if c else 'Sin categorizar',c['color'] if c else '#8194aa')]+=Decimal(r['amount'])
    return [dict(kind=k,category_id=i,name=n,color=c,amount=str(v)) for (k,i,n,c),v in sorted(totals.items(),key=lambda item:-item[1])]


def merchant_alias(j, metadata):
    # Display only; never change the evidence or the journal.
    if j.kind not in KINDS: return None
    categories={c['id'] for c in metadata['categories'] if c['kind']==j.kind}
    for r in sorted(metadata['rules'],key=lambda r:(r['priority'],r['id'])):
        if r['category_id'] in categories and normalize(r['pattern']) in normalize(j.description):
            return r.get('display_name') or None
    return None
