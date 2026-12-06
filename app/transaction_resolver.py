"""Conservative evidence resolver. Ambiguous or estimated evidence needs review."""
import re
from datetime import timedelta
from app.ledger import instant, money


def institution(value):
    key = re.sub(r'[^a-z0-9]','', (value or '').lower())
    return {'nubank':'nu','nu':'nu','mercadopago':'mercadopago','santander':'santander'}.get(key,key)

class Resolver:
    def __init__(self, ledger, income_rules=(), own_names=()):
        self.ledger=ledger
        self.income_rules=tuple(income_rules)
        self.own_names={n.casefold().strip() for n in own_names}
        self.evidence={}
        self.pending={}
        self.references={}
        self.terminal={}
        self.inactive_journals=set()

    def account(self, bank, last4=None, kind='asset'):
        if not bank: return None
        matches=[a for a in self.ledger.accounts.values() if institution(a.institution)==institution(bank) and a.kind==kind and not a.archived_at and (not last4 or last4 in a.last4)]
        return matches[0].id if len(matches)==1 else None

    def resolve(self, rows, guard=None):
        # Ingest all evidence before matching; order-independent for a batch.
        for row in rows:
            mid=row.get('message_id')
            if not mid: raise ValueError('missing evidence id')
            if mid in self.evidence and self.evidence[mid]!=row: raise ValueError('conflicting evidence id')
            self.evidence[mid]=row
        def result(mid,status,reason=None):
            return dict(message_id=mid,status=status,reason=reason,journal_id=self.ledger.sources.get(mid))
        def attach(mid,jid):
            self.ledger.sources[mid]=jid
        def post(mid,kind,src=None,dst=None,description=''):
            t=self.evidence[mid]['transaction']
            jid='email:'+mid
            self.ledger.record(jid,kind,t['amount'],t['occurred_at'],src,dst,description)
            attach(mid,jid)
            return jid
        eligible={}
        self.pending={}
        for mid,row in self.evidence.items():
            if mid in self.ledger.sources or mid in self.terminal: continue
            t=row.get('transaction') or {}
            if row.get('status')!='parsed': self.pending[mid]='parser_review'; continue
            try:
                at=instant(t.get('occurred_at'))
                if t.get('currency')!='MXN' or money(t['amount'])<=0: raise ValueError('invalid amount or currency')
            except (ValueError,TypeError,ArithmeticError,KeyError): self.pending[mid]='invalid_evidence'; continue
            if t.get('date_source')!='body': self.pending[mid]='estimated_date'; continue
            if at < self.ledger.activated_at: self.pending[mid]='historical'; continue
            if guard:
                reason=guard(row)
                if reason: self.pending[mid]=reason; continue
            # Manual records of the same amount near the notification require explicit linking.
            if any(not j.id.startswith(('email:', '@')) and abs(j.at-at)<=timedelta(days=1)
                   and sum(e.debit for e in j.entries)==money(t['amount']) for j in self.ledger.journals.values()):
                self.pending[mid]='possible_manual_duplicate'; continue
            eligible[mid]=row
        # Reference replay detection is scoped by reporting bank and kind.
        for mid,row in list(eligible.items()):
            t=row['transaction']; ref=t.get('reference')
            if not ref: continue
            key=(row['bank'],t['kind'],ref)
            signature=tuple(t.get(k) for k in ('amount','currency','source_last4','destination_last4','origin_institution','destination_institution','occurred_at'))
            prior=self.references.get(key)
            if prior and prior[0]!=mid:
                if prior[1]==signature and prior[0] in self.ledger.sources and self.ledger.sources[prior[0]] not in self.inactive_journals: attach(mid,self.ledger.sources[prior[0]])
                else: self.pending[mid]='reference_conflict_or_pending'
                eligible.pop(mid)
            else: self.references[key]=(mid,signature)
        # All known outgoing transfers (including earlier posted ones) can match receipts.
        outgoing={}
        for mid,row in self.evidence.items():
            t=row.get('transaction') or {}
            if self.ledger.sources.get(mid) in self.inactive_journals or t.get('kind')!='transfer_out' or (mid not in eligible and mid not in self.ledger.sources): continue
            src=self.account(row['bank'],t.get('source_last4'))
            dst=self.account(t.get('destination_institution'),t.get('destination_last4')) if t.get('destination_last4') else None
            if src and dst and src!=dst: outgoing[mid]=(src,dst)
        incoming={}
        for mid,row in eligible.items():
            t=row['transaction']
            if t['kind']!='transfer_in': continue
            dst=self.account(row['bank'],t.get('destination_last4'))
            if dst: incoming[mid]=dst
        matches={}
        for i,dst in incoming.items():
            t=eligible[i]['transaction']; candidates=[]
            for o,(src,odst) in outgoing.items():
                ot=self.evidence[o]['transaction']
                if odst!=dst or money(t['amount'])!=money(ot['amount']): continue
                if abs(instant(t['occurred_at'])-instant(ot['occurred_at']))>timedelta(minutes=10): continue
                origin=self.account(t.get('origin_institution'),t.get('source_last4')) if t.get('source_last4') else None
                if origin!=src and not (not t.get('origin_institution') and not t.get('source_last4') and (t.get('counterparty') or '').casefold().strip() in self.own_names): continue
                candidates.append(o)
            matches[i]=candidates
        for i,candidates in matches.items():
            if len(candidates)==1 and sum(candidates[0] in v for v in matches.values())==1:
                o=candidates[0]
                jid=self.ledger.sources.get(o)
                if jid and any(s!=o and j==jid and (self.evidence.get(s,{}).get('transaction') or {}).get('kind')=='transfer_in' for s,j in self.ledger.sources.items()):
                    self.pending[i]='already_matched_transfer'; continue
                if not jid: jid=post(o,'transfer',*outgoing[o])
                attach(i,jid)
            elif candidates: self.pending[i]='ambiguous_transfer'
        for mid,row in eligible.items():
            if mid in self.ledger.sources or mid in self.pending: continue
            t=row['transaction']; kind=t['kind']; bank=row['bank']
            if kind=='card_purchase':
                src=self.account(bank,t.get('source_last4'),'liability') if t.get('source_last4') else None
                if src: post(mid,'expense',src,description=t.get('merchant') or '')
            elif kind=='credit_card_payment':
                dst=self.account(bank,t.get('destination_last4'),'liability') if t.get('destination_last4') else None
                src=self.ledger.accounts[dst].payment_account if dst else None
                if src: post(mid,'card_payment',src,dst)
            elif kind=='transfer_out' and mid in outgoing:
                post(mid,'transfer',*outgoing[mid])
            elif kind=='transfer_in':
                dst=incoming.get(mid)
                src=self.account(t.get('origin_institution'),t.get('source_last4')) if t.get('source_last4') else None
                if dst and src and src!=dst:
                    # Without outgoing evidence, leave for review to avoid late duplicate.
                    self.pending[mid]='awaiting_outgoing_or_confirmation'
                elif dst and not src and any(institution(bank)==institution(r['bank']) and institution(t.get('origin_institution'))==institution(r['origin']) and r['concept'].casefold() in (t.get('payment_concept') or '').casefold() for r in self.income_rules if r.get('enabled',True) and r.get('concept') and r.get('origin')):
                    post(mid,'income',dst=dst,description=t.get('payment_concept') or '')
            if mid not in self.ledger.sources: self.pending.setdefault(mid,'unresolved_accounts_or_classification')
        return [result(mid,*self.terminal[mid]) if mid in self.terminal else result(mid,'posted' if mid in self.ledger.sources else 'historical' if self.pending.get(mid)=='historical' else 'review',self.pending.get(mid)) for mid in self.evidence]

    def confirm(self, message_id, kind, source=None, destination=None, at=None, existing_journal=None):
        """Explicit user decision, including linking evidence to a manual journal."""
        if message_id in self.ledger.sources: return self.ledger.sources[message_id]
        row=self.evidence[message_id]; t=row.get('transaction') or {}
        if row.get('status')!='parsed' or t.get('currency')!='MXN': raise ValueError('invalid evidence')
        if t.get('date_source')!='body' and at is None: raise ValueError('explicit operation date required')
        at=instant(at or t.get('occurred_at'))
        if at<self.ledger.activated_at: raise ValueError('historical movement')
        if existing_journal:
            j=self.ledger.journals[existing_journal]
            if j.kind!=kind or j.kind=='opening' or sum(e.debit for e in j.entries)!=money(t['amount']): raise ValueError('journal mismatch')
            jid=j.id
        else:
            jid='email:'+message_id
            self.ledger.record(jid,kind,t['amount'],at,source,destination)
        self.ledger.sources[message_id]=jid
        self.pending.pop(message_id,None)
        return jid
