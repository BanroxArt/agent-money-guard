"""Exact money handling.

Amounts are ``Decimal`` in minor-unit precision. Floats are refused at the
boundary: an agent that produces ``0.1 + 0.2`` should get an error, not a
payment of 0.30000000000000004.
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def to_money(value: object) -> Decimal:
    """Parse ``value`` into a two-decimal ``Decimal``.

    Accepts ``Decimal``, ``int`` and numeric strings. Rejects floats, NaN,
    infinities, and values with more than two decimal places that are not
    trailing zeros (``"10.005"`` is an error, ``"10.500"`` is fine).
    """
    if isinstance(value, (bool, float)):
        raise TypeError("money must be Decimal, int or str, not float or bool")
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, int):
        d = Decimal(value)
    elif isinstance(value, str):
        try:
            d = Decimal(value.strip().replace(",", ""))
        except InvalidOperation as exc:
            raise ValueError(f"not a number: {value!r}") from exc
    else:
        raise TypeError(f"cannot read money from {type(value).__name__}")
    if not d.is_finite():
        raise ValueError("money must be finite")
    q = d.quantize(CENT, rounding=ROUND_HALF_EVEN)
    if q != d:
        raise ValueError(f"more than two decimal places: {value!r}")
    return q


def fmt(amount: Decimal) -> str:
    """``1234.5`` -> ``'1,234.50'``."""
    return f"{amount:,.2f}"
