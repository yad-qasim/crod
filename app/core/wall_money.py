'''Money conversion and wall-upgrade affordability helpers.

These functions are deliberately pure so the production money gates can be tested
without a game window, OCR, screenshots, or input automation.
'''
from __future__ import annotations

import re

MILLION = 1_000_000
WALL_COST_CAP = 25_000_000
WALL_COST_MIN = 10_000


def millions_to_units(value):
    '''Convert a user-entered millions value to resource units without float truncation.'''
    try:
        return max(0, int(round(float(value or 0) * MILLION)))
    except (TypeError, ValueError, OverflowError):
        return 0


def valid_resource_amount(value):
    '''True for a real non-negative wallet amount; zero is valid, ``None`` is not.'''
    if value is None:
        return False
    try:
        return int(value) >= 0
    except (TypeError, ValueError, OverflowError):
        return False


def wall_threshold_reached(gold, elixir, threshold_units):
    '''The threshold is only a trigger: either resource crossing it starts a wall pass.'''
    threshold = max(0, int(threshold_units or 0))
    if threshold <= 0:
        return False
    return any(valid_resource_amount(v) and int(v) >= threshold for v in (gold, elixir))


def resource_can_pay(amount, cost_units):
    '''A resource may pay only when both sides of the comparison are known.'''
    cost = max(0, int(cost_units or 0))
    return cost > 0 and valid_resource_amount(amount) and int(amount) >= cost


def preferred_wall_payment_resource(gold, elixir, cost_units, *, prefer_fuller = False):
    '''Resource that should pay for a wall, or ``None`` when neither can.

    Elixir is the default because gold is also the attack-search currency. When
    ``prefer_fuller`` is set (the user's cheapest-order wall policy), spend the
    fuller resource instead so the other storage keeps absorbing farm loot.
    '''
    gold_ok = resource_can_pay(gold, cost_units)
    elixir_ok = resource_can_pay(elixir, cost_units)
    if gold_ok and elixir_ok:
        if prefer_fuller:
            return 'gold' if int(gold) > int(elixir) else 'elixir'
        return 'elixir'
    if gold_ok:
        return 'gold'
    if elixir_ok:
        return 'elixir'
    return None


def wallet_can_afford(gold, elixir, cost_units):
    '''True when at least one verified wallet resource can pay ``cost_units``.'''
    return resource_can_pay(gold, cost_units) or resource_can_pay(elixir, cost_units)


def normalize_wall_cost_digits(text, *, cap = WALL_COST_CAP, minimum = WALL_COST_MIN):
    '''Parse an OCR wall-cost fragment into resource units.

    OCR sometimes glues an icon or progress artifact onto the price. Wall costs are
    bounded, so trailing digits are discarded until the value is plausible. Returns
    ``None`` when the fragment cannot represent a wall price.
    '''
    digits = re.sub(r'\D', '', text or '')
    if not digits:
        return None
    try:
        value = int(digits)
    except ValueError:
        return None
    while value > cap and value >= 10:
        value //= 10
    if minimum <= value <= cap:
        return value
    return None
