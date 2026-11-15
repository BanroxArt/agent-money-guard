"""Holidays observed by the Federal Reserve Banks.

The rules follow the Board's published schedule (K.8, "Holidays Observed by the
Federal Reserve System"):

- A holiday that falls on a Sunday is observed on the following Monday.
- A holiday that falls on a Saturday is *not* moved. The Reserve Banks are open
  on the preceding Friday. The Saturday itself is still a holiday, which only
  matters to a calendar that otherwise counts Saturdays as business days.

Juneteenth (June 19) is included from 2022, the first year the Reserve Banks
closed for it. Years before 2000 are rejected rather than guessed at.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache

MIN_YEAR = 2000
MAX_YEAR = 2199

_MON, _THU, _SAT, _SUN = 0, 3, 5, 6


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """The n-th (1-based) given weekday of a month."""
    first = dt.date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + dt.timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> dt.date:
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - dt.timedelta(days=1)
    return last - dt.timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: dt.date) -> dt.date:
    return day + dt.timedelta(days=1) if day.weekday() == _SUN else day


@lru_cache(maxsize=256)
def federal_reserve_holidays(year: int) -> tuple[tuple[dt.date, str], ...]:
    """Holidays for ``year`` as (date the Reserve Banks treat as closed, name).

    Saturday holidays are returned on the Saturday. Sorted by date.
    """
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise ValueError(f"year {year} outside {MIN_YEAR}..{MAX_YEAR}")
    fixed = [
        (dt.date(year, 1, 1), "New Year's Day"),
        (dt.date(year, 7, 4), "Independence Day"),
        (dt.date(year, 11, 11), "Veterans Day"),
        (dt.date(year, 12, 25), "Christmas Day"),
    ]
    if year >= 2022:
        fixed.append((dt.date(year, 6, 19), "Juneteenth National Independence Day"))
    out = [(_observed(d), name) for d, name in fixed]
    out += [
        (_nth_weekday(year, 1, _MON, 3), "Birthday of Martin Luther King, Jr."),
        (_nth_weekday(year, 2, _MON, 3), "Washington's Birthday"),
        (_last_weekday(year, 5, _MON), "Memorial Day"),
        (_nth_weekday(year, 9, _MON, 1), "Labor Day"),
        (_nth_weekday(year, 10, _MON, 2), "Columbus Day"),
        (_nth_weekday(year, 11, _THU, 4), "Thanksgiving Day"),
    ]
    return tuple(sorted(out))


def federal_reserve_closures(year: int) -> frozenset[dt.date]:
    """Dates in ``year`` that are holidays under the rules above."""
    return frozenset(d for d, _ in federal_reserve_holidays(year))
