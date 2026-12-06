"""In-memory MXN double-entry ledger. No external writes."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

ZERO = Decimal('0.00')

def money(value):
    n = Decimal(str(value))
    if not n.is_finite() or n != n.quantize(Decimal('.01')):
        raise ValueError('invalid monetary precision')
    return n.quantize(Decimal('.01'))

def instant(value):
    d = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
    if not isinstance(d, datetime) or d.utcoffset() is None:
        raise ValueError('timezone required')
    return d

@dataclass(frozen=True)
class Account:
    id: str
    institution: str
    kind: str  # asset or liability
    last4: tuple[str, ...] = ()
    opening: str = '0.00'  # positive debt for liability
    payment_account: str | None = None
    opened_at: str | None = None
    archived_at: str | None = None

@dataclass(frozen=True)
class Entry:
    account: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO

@dataclass(frozen=True)
class Journal:
    id: str
    kind: str
    at: datetime
    entries: tuple[Entry, ...]
    description: str = ''

class Ledger:
    def __init__(self, accounts, activated_at):
        self.activated_at = instant(activated_at)
        accounts = list(accounts)
        self.accounts = {a.id: a for a in accounts}
        self.journals = {}
        self.sources = {}
        if len(self.accounts) != len(accounts): raise ValueError('duplicate account')
        for a in accounts:
            if not a.id or a.id.startswith('@') or a.kind not in ('asset','liability'):
                raise ValueError('invalid account')
            if a.payment_account and (a.kind != 'liability' or a.payment_account not in self.accounts or self.accounts[a.payment_account].kind != 'asset'):
                raise ValueError('invalid payment account')
            amount = money(a.opening)
            if amount < ZERO: raise ValueError('negative opening unsupported')
            if amount:
                debit, credit = (a.id,'@equity') if a.kind == 'asset' else ('@equity',a.id)
                self._post(Journal('@opening:'+a.id,'opening',self.activated_at,(Entry(debit,amount),Entry(credit,credit=amount))))

    def _post(self, journal):
        existing = self.journals.get(journal.id)
        if existing is not None:
            if existing != journal: raise ValueError('conflicting journal id')
            return existing
        if sum(e.debit-e.credit for e in journal.entries) != ZERO: raise ValueError('unbalanced journal')
        self.journals[journal.id] = journal
        return journal

    def record(self, id, kind, amount, at, source=None, destination=None, description=''):
        at = instant(at)
        amount = money(amount)
        if not id or id.startswith('@') or amount <= ZERO or at < self.activated_at: raise ValueError('invalid or historical movement')
        def require(account, kinds):
            if account not in self.accounts or self.accounts[account].kind not in kinds: raise ValueError('invalid account for movement')
            if self.accounts[account].archived_at: raise ValueError('Reactiva la cuenta antes de registrar movimientos')
            if self.accounts[account].opened_at and at < instant(self.accounts[account].opened_at): raise ValueError('Movimiento anterior a la apertura de la cuenta')
        if kind == 'expense':
            require(source,('asset','liability')); debit,credit='@expense',source
        elif kind in ('income','yield'):
            require(destination,('asset',)); debit,credit=destination,'@income'
        elif kind == 'transfer':
            require(source,('asset',)); require(destination,('asset',)); debit,credit=destination,source
        elif kind == 'card_payment':
            require(source,('asset',)); require(destination,('liability',)); debit,credit=destination,source
        else: raise ValueError('unsupported movement')
        if debit == credit: raise ValueError('same account')
        return self._post(Journal(id,kind,at,(Entry(debit,amount),Entry(credit,credit=amount)),description))

    def balance(self, account):
        a = self.accounts[account]
        n = sum((e.debit-e.credit for j in self.journals.values() for e in j.entries if e.account==account),ZERO)
        return n if a.kind=='asset' else -n

    def summary(self):
        balances = {a:self.balance(a) for a in self.accounts}
        assets = sum((v for a,v in balances.items() if self.accounts[a].kind=='asset'),ZERO)
        debt = sum((v for a,v in balances.items() if self.accounts[a].kind=='liability'),ZERO)
        expenses = sum((e.debit-e.credit for j in self.journals.values() for e in j.entries if e.account=='@expense'),ZERO)
        income = sum((e.credit-e.debit for j in self.journals.values() for e in j.entries if e.account=='@income'),ZERO)
        cash_flow = sum((e.debit-e.credit for j in self.journals.values() if j.kind!='opening' for e in j.entries if e.account in self.accounts and self.accounts[e.account].kind=='asset'),ZERO)
        return dict(balances=balances,assets=assets,debt=debt,net_worth=assets-debt,expenses=expenses,income=income,cash_flow=cash_flow)
