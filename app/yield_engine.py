"""Pure daily yield model, separate from the financial ledger.
Rates are nominal annual percentages; marginal tiers use cumulative upper caps.
End-of-day principal convention; no tax or bank-specific rounding assumptions.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
from app.ledger import money

ZERO = Decimal('0.00')
CENT = Decimal('.01')

@dataclass(frozen=True)
class Tier:
    cap: Decimal | None
    annual_percent: Decimal

@dataclass(frozen=True)
class Rate:
    effective: date
    tiers: tuple[Tier, ...]
    basis: int = 365


def decimal_string(value):
    if not isinstance(value, str):
        raise ValueError('decimal string required')
    try:
        n = Decimal(value)
    except ArithmeticError as exc:
        raise ValueError('invalid decimal') from exc
    if not n.is_finite():
        raise ValueError('finite decimal required')
    return n


def amount(value):
    return money(decimal_string(value))


def parse_day(value):
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError('ISO date required')
    return date.fromisoformat(value)


def prepare_rates(rows):
    rates = []
    for row in rows:
        effective = parse_day(row['effective'])
        basis = row.get('basis', 365)
        if type(basis) is not int or basis not in (360, 365, 366):
            raise ValueError('invalid day basis')
        tiers = []
        previous = ZERO
        for t in row['tiers']:
            cap = None if t['cap'] is None else amount(t['cap'])
            percent = decimal_string(t['annual_percent'])
            if not ZERO <= percent <= Decimal('100'):
                raise ValueError('invalid annual percentage')
            if previous is None or (cap is not None and cap <= previous):
                raise ValueError('caps must increase; unlimited tier must be last')
            tiers.append(Tier(cap, percent))
            previous = cap
        if not tiers:
            raise ValueError('at least one tier required')
        rates.append(Rate(effective, tuple(tiers), basis))
    rates.sort(key=lambda r:r.effective)
    if not rates or len({r.effective for r in rates}) != len(rates):
        raise ValueError('missing or duplicate effective dates')
    return rates


def daily_yield(principal, rate):
    """Only the portion in each band earns that band's rate; excess is zero."""
    with localcontext() as ctx:
        ctx.prec = 40
        principal = max(ZERO, principal)
        lower, total = ZERO, ZERO
        for tier in rate.tiers:
            upper = principal if tier.cap is None else min(principal, tier.cap)
            total += max(ZERO, upper-lower)*tier.annual_percent/Decimal(100)/rate.basis
            if tier.cap is None or principal <= tier.cap:
                break
            lower = tier.cap
        return total.quantize(CENT, rounding=ROUND_HALF_UP)


def simulate(config):
    """Anchor is confirmed balance BEFORE first modeled day.
    Movements are non-yield net flows for that day. Confirmed DAILY yield, if
    supplied, replaces that day's estimate (including explicit zero).
    Monthly lump-sum credits are not daily confirmations: re-anchor instead.
    """
    start, end = parse_day(config['start']), parse_day(config['end'])
    if not 0 <= (end-start).days <= 3650:
        raise ValueError('invalid period (maximum 3651 days)')
    opening = amount(config['opening'])
    if opening < ZERO:
        raise ValueError('negative opening')
    rates = prepare_rates(config['rates'])
    if rates[0].effective > start:
        raise ValueError('missing rate at start')
    def day_map(key, nonnegative=False):
        result = {}
        for k,v in config.get(key, {}).items():
            day, n = parse_day(k), amount(v)
            if not start <= day <= end or (nonnegative and n < ZERO):
                raise ValueError('invalid daily input')
            result[day] = n
        return result
    flows = day_map('movements')
    actuals = day_map('confirmed_daily_yield', True)
    confirmed = projected = opening
    estimated_total = actual_total = ZERO
    output = []
    index = 0
    day = start
    while day <= end:
        while index+1 < len(rates) and rates[index+1].effective <= day:
            index += 1
        flow = flows.get(day, ZERO)
        confirmed += flow
        projected += flow
        estimate = daily_yield(projected, rates[index])
        actual = actuals.get(day)
        if actual is None:
            projected += estimate
            estimated_total += estimate
        else:
            confirmed += actual
            projected += actual
            actual_total += actual
        output.append(dict(date=day.isoformat(), rate_effective=rates[index].effective.isoformat(), movement=str(flow), estimated_yield=str(estimate) if actual is None else None, confirmed_yield=str(actual) if actual is not None else None, confirmed_balance=str(confirmed), projected_balance=str(projected)))
        day += timedelta(days=1)
    return dict(days=output, summary=dict(confirmed_balance=str(confirmed), projected_balance=str(projected), unconfirmed_yield=str(estimated_total), confirmed_yield=str(actual_total)))
