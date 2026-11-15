import datetime as dt

import pytest

from moneyguard.busdays import FEDERAL_RESERVE
from moneyguard.holidays import federal_reserve_holidays

D = dt.date

# Federal Reserve Board, "K.8 - Holidays Observed by the Federal Reserve System
# 2026-2030". Dates the Reserve Banks are closed, Monday to Friday. Saturday
# holidays (July 4, 2026; June 19 and December 25, 2027; January 1 and
# November 11, 2028) are left out because the Banks open on the Friday before.
K8 = {
    2026: [
        D(2026, 1, 1), D(2026, 1, 19), D(2026, 2, 16), D(2026, 5, 25), D(2026, 6, 19),
        D(2026, 9, 7), D(2026, 10, 12), D(2026, 11, 11), D(2026, 11, 26), D(2026, 12, 25),
    ],
    2027: [
        D(2027, 1, 1), D(2027, 1, 18), D(2027, 2, 15), D(2027, 5, 31), D(2027, 7, 5),
        D(2027, 9, 6), D(2027, 10, 11), D(2027, 11, 11), D(2027, 11, 25),
    ],
    2028: [
        D(2028, 1, 17), D(2028, 2, 21), D(2028, 5, 29), D(2028, 6, 19), D(2028, 7, 4),
        D(2028, 9, 4), D(2028, 10, 9), D(2028, 11, 23), D(2028, 12, 25),
    ],
    2029: [
        D(2029, 1, 1), D(2029, 1, 15), D(2029, 2, 19), D(2029, 5, 28), D(2029, 6, 19),
        D(2029, 7, 4), D(2029, 9, 3), D(2029, 10, 8), D(2029, 11, 12), D(2029, 11, 22),
        D(2029, 12, 25),
    ],
    2030: [
        D(2030, 1, 1), D(2030, 1, 21), D(2030, 2, 18), D(2030, 5, 27), D(2030, 6, 19),
        D(2030, 7, 4), D(2030, 9, 2), D(2030, 10, 14), D(2030, 11, 11), D(2030, 11, 28),
        D(2030, 12, 25),
    ],
}  # fmt: skip


@pytest.mark.parametrize("year", sorted(K8))
def test_matches_published_schedule(year: int) -> None:
    assert FEDERAL_RESERVE.holidays_in(year) == K8[year]


@pytest.mark.parametrize(
    "day",
    [D(2026, 7, 3), D(2027, 6, 18), D(2027, 12, 24), D(2027, 12, 31), D(2028, 11, 10)],
)
def test_friday_before_a_saturday_holiday_is_open(day: dt.date) -> None:
    assert day.weekday() == 4
    assert FEDERAL_RESERVE.is_business_day(day)


def test_sunday_holiday_moves_to_monday() -> None:
    names = dict(federal_reserve_holidays(2027))
    assert names[D(2027, 7, 5)] == "Independence Day"
    assert D(2027, 7, 4) not in names


def test_saturday_holiday_stays_on_saturday() -> None:
    names = dict(federal_reserve_holidays(2026))
    assert names[D(2026, 7, 4)] == "Independence Day"


def test_juneteenth_from_2022() -> None:
    assert D(2021, 6, 18) not in dict(federal_reserve_holidays(2021))
    assert D(2022, 6, 20) in dict(federal_reserve_holidays(2022))  # Sunday -> Monday


def test_eleven_holidays_a_year_from_2022() -> None:
    for year in range(2022, 2100):
        assert len(federal_reserve_holidays(year)) == 11


@pytest.mark.parametrize("year", [1999, 2200])
def test_out_of_range_year(year: int) -> None:
    with pytest.raises(ValueError):
        federal_reserve_holidays(year)


def test_floating_holidays_fall_on_the_right_weekday() -> None:
    for year in range(2000, 2100):
        names = {n: d for d, n in federal_reserve_holidays(year)}
        assert names["Thanksgiving Day"].weekday() == 3
        assert 22 <= names["Thanksgiving Day"].day <= 28
        assert names["Memorial Day"].weekday() == 0
        assert names["Memorial Day"].day >= 25
        for n in ("Birthday of Martin Luther King, Jr.", "Washington's Birthday", "Labor Day"):
            assert names[n].weekday() == 0
