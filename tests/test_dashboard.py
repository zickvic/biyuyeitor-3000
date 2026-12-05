from datetime import datetime
from app.dashboard import dashboard
from app.ledger import Ledger, Account
from app.web import app
from fastapi.testclient import TestClient


def test_dashboard_history_and_transfers():
    ledger=Ledger([Account('a','nu','asset',opening='1000'),Account('b','santander','asset'),Account('c','nu','liability',opening='100')],'2026-12-01T12:00:00-06:00')
    ledger.record('transfer','transfer','200','2026-12-02T10:00:00-06:00',source='a',destination='b')
    ledger.record('purchase','expense','40','2026-12-02T11:00:00-06:00',source='c')
    ledger.record('payment','card_payment','50','2026-12-03T10:00:00-06:00',source='a',destination='c')
    ledger.record('yield','yield','2','2026-12-03T11:00:00-06:00',destination='a')
    r=dashboard(ledger,datetime.fromisoformat('2026-12-04T12:00:00-06:00'))
    assert r['opening_net_worth']=='900.00'
    assert [p['net_worth'] for p in r['history']]==['900.00','860.00','862.00','862.00']
    assert [a['id'] for a in r['activity']]==['yield','payment','purchase','transfer']
    assert r['activity'][1]['net_change']=='0.00'
    assert r['activity'][2]['net_change']=='-40.00'


def test_dashboard_timezone_future_and_window():
    ledger=Ledger([Account('a','nu','asset',opening='100')],'2024-01-01T00:00:00-06:00')
    ledger.record('income','income','10','2026-12-04T02:00:00+00:00',destination='a')
    ledger.record('future','income','20','2026-12-04T23:00:00-06:00',destination='a')
    r=dashboard(ledger,datetime.fromisoformat('2026-12-04T12:00:00-06:00'))
    assert len(r['history'])==365
    assert r['history'][-2]=={'date':'2026-12-03','net_worth':'110.00'}
    assert r['history'][-1]['net_worth']=='110.00'
    assert len(r['activity'])==1


def test_dashboard_auth():
    assert TestClient(app).get('/api/dashboard').status_code==401
