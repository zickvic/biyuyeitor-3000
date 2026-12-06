from app.statement_import import extract, match_rows
from app.ledger import Ledger, Account
from app.categories import merchant_alias

def test_statement_summary_and_rows():
    result=extract('Periodo: Del 1 NOV 2026 al 30 NOV 2026\nFecha limite de pago: 15 DIC 2026\nPago para no generar intereses: $100.00\nSaldo deudor total: $0.00\nLimite de credito $500.00\nCredito disponible $400.00\n20 NOV 2026 21 NOV 2026 Store +$100.00','nu')
    assert result['cutoff_date']=='2026-11-30'
    assert result['due_date']=='2026-12-15'
    assert result['statement_balance']=='100.00'
    assert result['interest_free_payment']=='100.00'
    assert result['rows'][0]['amount']=='100.00'

def test_matching_and_ambiguity():
    l=Ledger([Account('card','nu','liability')],'2026-11-01T00:00:00-06:00')
    j=l.record('one','expense','100','2026-11-20T10:00:00-06:00','card',description='Uber')
    row=dict(date='2026-11-20',amount='100.00',kind='expense',description='Taxi')
    assert match_rows([row],l,'card')[0]['status']=='candidate'
    assert all(x['status']=='ambiguous' for x in match_rows([row,row],l,'card'))
    assert match_rows([dict(row,date='2026-10-20')],l,'card')[0]['status']=='historical'
    assert match_rows([dict(row,amount='101.00')],l,'card')[0]['status']=='missing'
    assert merchant_alias(j,dict(categories=[dict(id=1,kind='expense')],rules=[dict(id=1,category_id=1,pattern='uber',priority=1,display_name='Taxi')]))=='Taxi'
    assert j.description=='Uber'
