"""Decimal money maths on strings, so amounts never pass through floats.

License: LGPL-3
"""
import re
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

_AMOUNT = re.compile(r'^\d+(\.\d+)?$')


def norm(v, dp=2):
    """"12.3" -> "12.30"; refuses anything that isn't a plain non-negative decimal."""
    s = str(v).strip()
    if not _AMOUNT.match(s):
        raise ValueError('not an amount: ' + s)
    return round_(s, dp)


def round_(v, dp=2):
    """Half-up rounding to dp decimals."""
    q = Decimal(1).scaleb(-dp)
    r = Decimal(str(v)).quantize(q, rounding=ROUND_HALF_UP)
    if r == 0:
        r = abs(r)
    return format(r, 'f')


def cmp(a, b, dp=2):
    """Compare at dp decimals (cut, not rounded, like bccomp)."""
    q = Decimal(1).scaleb(-dp)
    x, y = Decimal(str(a)).quantize(q, rounding=ROUND_DOWN), Decimal(str(b)).quantize(q, rounding=ROUND_DOWN)
    return (x > y) - (x < y)


def to_usd(amount, rate, dp=2):
    """amount x rate (US dollars per unit of the store currency), rounded half-up."""
    rate = str(rate)
    if not _AMOUNT.match(rate) or Decimal(rate) <= 0:
        raise ValueError('bad exchange rate')
    return round_(Decimal(str(amount)) * Decimal(rate), dp)
