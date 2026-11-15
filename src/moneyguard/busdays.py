"""Banking-day arithmetic over a weekly mask plus a set of closed dates.

ACH return and reversal windows are counted in banking days after the
settlement date, so the rail rules need a calendar. The default is Monday to
Friday with the Federal Reserve holidays, which is what the ACH operators
settle on. Institutions that differ can pass their own mask and closures.

All counts are exclusive of the start date: ``add(d, 1)`` is the first business
day strictly after ``d``, whether or not ``d`` is itself a business day. That is
how "the second banking day following the settlement date" reads.

``add`` does not walk day by day. It jumps whole weeks using the mask, then
corrects for the closures it stepped over, repeating until no new closure falls
inside the jump. The cost is O(n / 7 + closures crossed) rather than O(n).
"""

from __future__ import annotations

import bisect
import datetime as dt
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from .holidays import federal_reserve_closures

MON_FRI = frozenset({0, 1, 2, 3, 4})
MON_SAT = frozenset({0, 1, 2, 3, 4, 5})

HolidaySource = Callable[[int], Iterable[dt.date]]


def _no_holidays(_year: int) -> Iterable[dt.date]:
    return ()


@dataclass(frozen=True)
class BusinessCalendar:
    """A business-day calendar.

    ``weekmask`` holds the weekdays (Monday is 0) the institution is open.
    ``holidays`` maps a year to the dates closed in it. ``extra_closed`` adds
    one-off closures (a storm, a systems outage the institution treats as a
    closure); ``extra_open`` forces dates open even if the mask or the holiday source says
    otherwise.
    """

    weekmask: frozenset[int] = MON_FRI
    holidays: HolidaySource = federal_reserve_closures
    extra_closed: frozenset[dt.date] = frozenset()
    extra_open: frozenset[dt.date] = frozenset()
    _cache: dict[int, list[int]] = field(
        default_factory=dict, init=False, repr=False, compare=False, hash=False
    )

    def __post_init__(self) -> None:
        if not self.weekmask or not self.weekmask <= set(range(7)):
            raise ValueError("weekmask must be a non-empty subset of 0..6")
        if self.extra_closed & self.extra_open:
            raise ValueError("a date cannot be both closed and open")

    # -- exceptions to the weekly mask, as sorted ordinals per year ----------

    def _year(self, year: int) -> list[int]:
        """Sorted ordinals in ``year`` whose status differs from the mask.

        Positive entries are mask days that are closed; negative entries are
        non-mask days that are open (stored negated so one list serves both).
        """
        got = self._cache.get(year)
        if got is not None:
            return got
        closed = {d for d in self.holidays(year) if d.year == year}
        closed |= {d for d in self.extra_closed if d.year == year}
        closed -= self.extra_open
        out = sorted(d.toordinal() for d in closed if d.weekday() in self.weekmask)
        extra = sorted(
            d.toordinal()
            for d in self.extra_open
            if d.year == year and d.weekday() not in self.weekmask
        )
        merged = sorted(out + [-o for o in extra], key=abs)
        self._cache[year] = merged
        return merged

    def is_business_day(self, day: dt.date) -> bool:
        if day in self.extra_open:
            return True
        if day in self.extra_closed or day.weekday() not in self.weekmask:
            return False
        return day.toordinal() not in self._year(day.year)

    # -- counting ------------------------------------------------------------

    def _mask_days_between(self, a: int, b: int) -> int:
        """Mask days in the ordinal range (a, b]."""
        if b <= a:
            return 0
        weeks, rem = divmod(b - a, 7)
        n = weeks * len(self.weekmask)
        wd = dt.date.fromordinal(a).weekday()
        for i in range(1, rem + 1):
            if (wd + i) % 7 in self.weekmask:
                n += 1
        return n

    def _adjust_between(self, a: int, b: int) -> int:
        """Net change from closures (-1 each) and openings (+1 each) in (a, b]."""
        if b <= a:
            return 0
        delta = 0
        y0 = dt.date.fromordinal(a + 1).year
        y1 = dt.date.fromordinal(b).year
        for year in range(y0, y1 + 1):
            ords = self._year(year)
            keys = [abs(o) for o in ords]
            lo = bisect.bisect_right(keys, a)
            hi = bisect.bisect_right(keys, b)
            for o in ords[lo:hi]:
                delta += -1 if o > 0 else 1
        return delta

    def count(self, start: dt.date, end: dt.date) -> int:
        """Business days in (start, end]. Zero if end <= start."""
        a, b = start.toordinal(), end.toordinal()
        return self._mask_days_between(a, b) + self._adjust_between(a, b)

    def _mask_offset(self, a: int, k: int) -> int:
        """Ordinal of the k-th mask day strictly after ordinal a (k >= 1)."""
        per_week = len(self.weekmask)
        weeks = (k - 1) // per_week
        a += 7 * weeks
        k -= weeks * per_week
        wd = dt.date.fromordinal(a).weekday()
        i = 0
        while k:
            i += 1
            if (wd + i) % 7 in self.weekmask:
                k -= 1
        return a + i

    def add(self, start: dt.date, n: int) -> dt.date:
        """The n-th business day strictly after ``start``. ``add(d, 0) == d``."""
        if n < 0:
            raise ValueError("n must be >= 0")
        if n == 0:
            return start
        a = start.toordinal()
        b = self._mask_offset(a, n)
        # Each pass: count business days actually in (a, b]; if short, extend.
        have = n + self._adjust_between(a, b)
        while have != n or not self.is_business_day(dt.date.fromordinal(b)):
            if have < n:
                nb = self._mask_offset(b, n - have)
                have += (n - have) + self._adjust_between(b, nb)
                b = nb
            else:
                # Openings pushed the count past n: walk back to the n-th day.
                b -= 1
                while not self.is_business_day(dt.date.fromordinal(b)):
                    b -= 1
                have = self.count(start, dt.date.fromordinal(b))
        return dt.date.fromordinal(b)

    def next_business_day(self, day: dt.date) -> dt.date:
        """``day`` itself if it is a business day, else the next one."""
        return day if self.is_business_day(day) else self.add(day, 1)

    def holidays_in(self, year: int) -> list[dt.date]:
        """Mask days in ``year`` that are closed."""
        return [dt.date.fromordinal(o) for o in self._year(year) if o > 0]


FEDERAL_RESERVE = BusinessCalendar()
"""Monday to Friday, closed on Federal Reserve holidays."""


def weekdays_only() -> BusinessCalendar:
    """Monday to Friday with no holidays. Useful in tests and examples."""
    return BusinessCalendar(holidays=_no_holidays)


def from_iterable(dates: Iterable[dt.date], weekmask: frozenset[int] = MON_FRI) -> BusinessCalendar:
    """A calendar with a fixed list of closed dates instead of a rule."""
    by_year: dict[int, set[dt.date]] = {}
    for d in dates:
        by_year.setdefault(d.year, set()).add(d)
    frozen = {y: frozenset(s) for y, s in by_year.items()}

    def source(year: int) -> Iterable[dt.date]:
        return frozen.get(year, frozenset())

    return BusinessCalendar(weekmask=weekmask, holidays=source)
