from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from moneyguard.money import fmt, to_money


@pytest.mark.parametrize(
    "raw, want",
    [
        ("10", "10.00"),
        ("10.5", "10.50"),
        ("1,234.56", "1234.56"),
        (7, "7.00"),
        (Decimal("3.100"), "3.10"),
        (" 2.00 ", "2.00"),
    ],
)
def test_parses(raw: object, want: str) -> None:
    assert to_money(raw) == Decimal(want)
    assert str(to_money(raw)) == want


@pytest.mark.parametrize("raw", [0.1, True, 1.5])
def test_rejects_float_and_bool(raw: object) -> None:
    with pytest.raises(TypeError):
        to_money(raw)


@pytest.mark.parametrize("raw", ["10.005", "abc", "NaN", "Infinity", Decimal("1.001")])
def test_rejects_bad_values(raw: object) -> None:
    with pytest.raises(ValueError):
        to_money(raw)


def test_rejects_other_types() -> None:
    with pytest.raises(TypeError):
        to_money([1])


def test_fmt() -> None:
    assert fmt(Decimal("1234.5")) == "1,234.50"


@given(st.integers(min_value=-(10**12), max_value=10**12))
def test_round_trips_cents(cents: int) -> None:
    d = Decimal(cents) / 100
    assert to_money(str(d)) == d
