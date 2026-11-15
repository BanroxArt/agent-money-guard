import datetime as dt

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from moneyguard.busdays import (
    FEDERAL_RESERVE,
    MON_FRI,
    MON_SAT,
    BusinessCalendar,
    from_iterable,
    weekdays_only,
)

D = dt.date


def naive_add(cal: BusinessCalendar, start: dt.date, n: int) -> dt.date:
    d = start
    while n:
        d += dt.timedelta(days=1)
        if cal.is_business_day(d):
            n -= 1
    return d


def naive_count(cal: BusinessCalendar, a: dt.date, b: dt.date) -> int:
    n, d = 0, a
    while d < b:
        d += dt.timedelta(days=1)
        n += cal.is_business_day(d)
    return n


dates = st.dates(min_value=D(2000, 1, 1), max_value=D(2190, 12, 31))
masks = st.frozensets(st.integers(0, 6), min_size=1)


@st.composite
def calendars(draw: st.DrawFn) -> BusinessCalendar:
    mask = draw(masks)
    base = draw(dates)
    near = st.integers(0, 400).map(lambda k: base + dt.timedelta(days=k))
    closed = draw(st.frozensets(near, max_size=40))
    opened = draw(st.frozensets(near, max_size=10)) - closed
    fed = draw(st.booleans())
    if fed:
        return BusinessCalendar(weekmask=mask, extra_closed=closed, extra_open=opened)
    return BusinessCalendar(
        weekmask=mask, holidays=lambda _y: (), extra_closed=closed, extra_open=opened
    )


@settings(max_examples=400, deadline=None)
@given(calendars(), st.integers(0, 120), st.data())
def test_add_matches_day_by_day_walk(cal: BusinessCalendar, n: int, data: st.DataObject) -> None:
    start = data.draw(st.dates(min_value=D(2000, 1, 1), max_value=D(2190, 1, 1)))
    assert cal.add(start, n) == naive_add(cal, start, n)


@settings(max_examples=300, deadline=None)
@given(calendars(), dates, st.integers(0, 300))
def test_count_matches_day_by_day_walk(cal: BusinessCalendar, a: dt.date, span: int) -> None:
    b = a + dt.timedelta(days=span)
    if b.year > 2199:
        return
    assert cal.count(a, b) == naive_count(cal, a, b)


@settings(max_examples=300, deadline=None)
@given(dates, st.integers(1, 400))
def test_add_and_count_are_inverse(start: dt.date, n: int) -> None:
    end = FEDERAL_RESERVE.add(start, n)
    assert FEDERAL_RESERVE.is_business_day(end)
    assert FEDERAL_RESERVE.count(start, end) == n
    assert FEDERAL_RESERVE.count(start, end - dt.timedelta(days=1)) == n - 1


@given(dates, st.integers(0, 50), st.integers(0, 50))
def test_add_composes(start: dt.date, m: int, n: int) -> None:
    assert FEDERAL_RESERVE.add(FEDERAL_RESERVE.add(start, m), n) == FEDERAL_RESERVE.add(
        start, m + n
    )


def test_count_is_zero_for_empty_or_reversed_range() -> None:
    assert FEDERAL_RESERVE.count(D(2026, 5, 1), D(2026, 5, 1)) == 0
    assert FEDERAL_RESERVE.count(D(2026, 5, 2), D(2026, 5, 1)) == 0


def test_start_day_is_never_counted() -> None:
    # Wednesday before Thanksgiving 2026: Thursday is closed, Friday is day 1.
    assert FEDERAL_RESERVE.add(D(2026, 11, 25), 1) == D(2026, 11, 27)
    # Starting on a Saturday: Monday is day 1.
    assert FEDERAL_RESERVE.add(D(2026, 11, 14), 1) == D(2026, 11, 16)


def test_ten_business_days_across_thanksgiving() -> None:
    assert FEDERAL_RESERVE.add(D(2026, 11, 25), 10) == D(2026, 12, 10)
    assert weekdays_only().add(D(2026, 11, 25), 10) == D(2026, 12, 9)


def test_ten_business_days_across_christmas_and_new_year() -> None:
    # Dec 25 2026 and Jan 1 2027 are both Fridays.
    assert FEDERAL_RESERVE.add(D(2026, 12, 21), 10) == D(2027, 1, 6)


def test_saturday_business_day_institution() -> None:
    # Comment 2(d)-2: Saturday counts only if back-office work is done.
    cal = BusinessCalendar(weekmask=MON_SAT)
    assert cal.add(D(2026, 11, 13), 1) == D(2026, 11, 14)
    # July 4, 2026 is a Saturday holiday: closed for a Saturday institution.
    assert not cal.is_business_day(D(2026, 7, 4))
    assert cal.is_business_day(D(2026, 7, 3))


def test_extra_closure_and_opening() -> None:
    storm = D(2026, 12, 2)
    cal = BusinessCalendar(extra_closed=frozenset({storm}))
    assert cal.add(D(2026, 11, 25), 10) == D(2026, 12, 11)
    opened = BusinessCalendar(extra_open=frozenset({D(2026, 11, 26)}))
    assert opened.add(D(2026, 11, 25), 1) == D(2026, 11, 26)


def test_fixed_list_calendar() -> None:
    cal = from_iterable([D(2026, 3, 2)])
    assert cal.add(D(2026, 2, 27), 1) == D(2026, 3, 3)
    assert cal.weekmask == MON_FRI


def test_next_business_day() -> None:
    assert FEDERAL_RESERVE.next_business_day(D(2026, 11, 26)) == D(2026, 11, 27)
    assert FEDERAL_RESERVE.next_business_day(D(2026, 11, 27)) == D(2026, 11, 27)


def test_bad_inputs() -> None:
    with pytest.raises(ValueError):
        FEDERAL_RESERVE.add(D(2026, 1, 1), -1)
    with pytest.raises(ValueError):
        BusinessCalendar(weekmask=frozenset())
    with pytest.raises(ValueError):
        BusinessCalendar(weekmask=frozenset({7}))
    day = D(2026, 1, 2)
    with pytest.raises(ValueError):
        BusinessCalendar(extra_closed=frozenset({day}), extra_open=frozenset({day}))


@settings(max_examples=300, deadline=None)
@given(masks, dates, st.integers(1, 60))
def test_mask_offset_lands_on_the_kth_mask_day(
    mask: frozenset[int], start: dt.date, k: int
) -> None:
    # The week jump inside add() is self-correcting, so test the helper directly.
    cal = BusinessCalendar(weekmask=mask, holidays=lambda _y: ())
    end = dt.date.fromordinal(cal._mask_offset(start.toordinal(), k))
    assert end.weekday() in mask
    assert cal._mask_days_between(start.toordinal(), end.toordinal()) == k
