# Personal Finance Manager

Patch 01 - Project Foundation. Local only; no bank access or cloud services yet.

## Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
python -m app
python -m pytest -q
```

Use Python 3.11 or newer. Never commit .env or real bank emails.

## Design decisions

- MXN initially; Mexico City timezone; use Decimal for monetary amounts in future ledger.
- Opening snapshot with explicit effective timestamp; older operations do not affect opening balances.
- Daily estimated compound yield, configurable marginal tiers and effective dates; reconcile actual credited interest monthly, without double counting.
- Distinguish liquidity, cash outflow, expenses, debt and net worth.
- Manual income and expense entries, cash accounts, internal transfers and virtual reserves.
- Recurring payment schedules are forecasts until matched or manually confirmed; never duplicate actual transactions.
- Bank messages are evidence, not the ledger. Deduplicate and reconcile; uncertain operations require review.
- Separate personal infrastructure from employer systems.

Next patch: Microsoft Graph delegated read-only authentication and local email retrieval. No actual email data included.
