"""Time-windowed sums and counts per key.

Limits and velocity rules all ask the same question: how much, and how many,
for this key between ``start`` and ``end``? A linear scan over the history
works until an account has a few thousand payments. Here each key keeps its
event times sorted with a running prefix sum, so a query is two bisections
and a subtraction.

Events normally arrive in time order and are appended in O(1). An event that
arrives out of order is inserted and the prefix sums after it are rebuilt,
O(n) for that key; that is rare in a payment flow and keeps the read path
simple. ``remove`` exists for releasing reservations (held payments that are
rejected); it is O(n) for the key.
"""

from __future__ import annotations

import bisect
import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class _Series:
    times: list[dt.datetime] = field(default_factory=list)
    amounts: list[Decimal] = field(default_factory=list)
    ids: list[str] = field(default_factory=list)
    prefix: list[Decimal] = field(default_factory=lambda: [Decimal(0)])

    def rebuild(self, start: int) -> None:
        del self.prefix[start + 1 :]
        acc = self.prefix[start]
        for a in self.amounts[start:]:
            acc += a
            self.prefix.append(acc)


@dataclass(frozen=True)
class Window:
    total: Decimal
    count: int


class WindowIndex:
    def __init__(self) -> None:
        self._s: dict[str, _Series] = {}

    def add(self, key: str, at: dt.datetime, amount: Decimal, event_id: str) -> None:
        s = self._s.setdefault(key, _Series())
        if not s.times or at >= s.times[-1]:
            s.times.append(at)
            s.amounts.append(amount)
            s.ids.append(event_id)
            s.prefix.append(s.prefix[-1] + amount)
            return
        i = bisect.bisect_right(s.times, at)
        s.times.insert(i, at)
        s.amounts.insert(i, amount)
        s.ids.insert(i, event_id)
        s.rebuild(i)

    def remove(self, key: str, event_id: str) -> bool:
        s = self._s.get(key)
        if s is None:
            return False
        try:
            i = s.ids.index(event_id)
        except ValueError:
            return False
        del s.times[i]
        del s.amounts[i]
        del s.ids[i]
        s.rebuild(i)
        return True

    def query(self, key: str, start: dt.datetime, end: dt.datetime) -> Window:
        """Sum and count of events with ``start < t <= end``."""
        s = self._s.get(key)
        if s is None or end <= start:
            return Window(Decimal(0), 0)
        lo = bisect.bisect_right(s.times, start)
        hi = bisect.bisect_right(s.times, end)
        return Window(s.prefix[hi] - s.prefix[lo], hi - lo)

    def amounts(self, key: str, start: dt.datetime, end: dt.datetime) -> list[Decimal]:
        s = self._s.get(key)
        if s is None or end <= start:
            return []
        lo = bisect.bisect_right(s.times, start)
        hi = bisect.bisect_right(s.times, end)
        return s.amounts[lo:hi]

    def all_amounts(self, key: str) -> list[Decimal]:
        s = self._s.get(key)
        return list(s.amounts) if s else []

    def last_amounts(self, key: str, n: int) -> list[Decimal]:
        """The ``n`` most recent amounts, oldest first. O(n), not O(history)."""
        s = self._s.get(key)
        if s is None or n <= 0:
            return []
        return s.amounts[-n:]
