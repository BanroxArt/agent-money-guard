"""Idempotency keys for payment tool calls.

Agents retry. A tool call that timed out may have gone through, and a model
that "tries again" with a fresh key pays twice. Two layers handle this:

1. Same key: the stored result is replayed and the executor is not called
   again. The same key with a different payload is a conflict, never a
   silent overwrite.
2. Different key, same payment: handled by the policy's duplicate rules
   (``policy.py``), because no key scheme can catch a caller that mints a new
   key per attempt.

Fingerprints are SHA-256 over a canonical JSON encoding in the style of RFC
8785: object keys sorted by code point, no insignificant whitespace, and
decimals written as strings so ``Decimal("10.0")`` and ``Decimal("10.00")``
hash the same after quantizing. While a call is in flight the key holds a
lease with a fencing token, so a worker that stalls past its lease cannot
record a result over the worker that took over.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any


def canonical_json(value: Any) -> str:
    """Deterministic JSON text for ``value``.

    Supports dict (string keys), list, tuple, str, int, bool, None and
    ``Decimal``. Floats are rejected: their decimal expansion is the classic
    source of "same request, different hash".
    """
    return json.dumps(_canon(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _canon(v: Any) -> Any:
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        raise TypeError("floats are not allowed in fingerprinted payloads")
    if isinstance(v, Decimal):
        if not v.is_finite():
            raise ValueError("non-finite decimal")
        return format(v.normalize(), "f") if v != 0 else "0"
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if not isinstance(k, str):
                raise TypeError("object keys must be strings")
            out[k] = _canon(x)
        return out
    if isinstance(v, (list, tuple)):
        return [_canon(x) for x in v]
    raise TypeError(f"cannot fingerprint {type(v).__name__}")


def fingerprint(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class Begin(StrEnum):
    NEW = "new"
    """Caller owns the key now and must call ``complete`` with the token."""
    REPLAY = "replay"
    """Already completed with the same payload; ``result`` holds the answer."""
    CONFLICT = "conflict"
    """Key was used for a different payload."""
    IN_FLIGHT = "in_flight"
    """Another caller holds a live lease. Retry later; do not execute."""


@dataclass
class _Record:
    fp: str
    token: int
    lease_until: dt.datetime
    expires: dt.datetime
    result: dict[str, object] | None = None


@dataclass(frozen=True)
class BeginResult:
    outcome: Begin
    token: int = 0
    result: dict[str, object] | None = None


class StaleToken(Exception):
    """A worker whose lease was taken over tried to record a result."""


class IdempotencyStore:
    """In-memory key store. One process; swap in a database for more.

    ``lease`` bounds how long one attempt may hold a key. ``retention`` is
    how long a completed key is remembered. Keep retention longer than the
    longest retry loop any caller runs.
    """

    def __init__(
        self,
        *,
        lease: dt.timedelta = dt.timedelta(seconds=30),
        retention: dt.timedelta = dt.timedelta(hours=72),
    ) -> None:
        if lease <= dt.timedelta(0) or retention < lease:
            raise ValueError("need 0 < lease <= retention")
        self.lease = lease
        self.retention = retention
        self._recs: dict[str, _Record] = {}
        self._next_token = 1

    def __len__(self) -> int:
        return len(self._recs)

    def begin(self, key: str, fp: str, now: dt.datetime) -> BeginResult:
        rec = self._recs.get(key)
        if rec is not None and rec.expires <= now:
            del self._recs[key]
            rec = None
        if rec is None:
            token = self._take_token()
            self._recs[key] = _Record(fp, token, now + self.lease, now + self.retention)
            return BeginResult(Begin.NEW, token)
        if rec.fp != fp:
            return BeginResult(Begin.CONFLICT)
        if rec.result is not None:
            return BeginResult(Begin.REPLAY, rec.token, rec.result)
        if rec.lease_until > now:
            return BeginResult(Begin.IN_FLIGHT)
        # Lease ran out with no result: the previous attempt died or stalled.
        rec.token = self._take_token()
        rec.lease_until = now + self.lease
        return BeginResult(Begin.NEW, rec.token)

    def complete(self, key: str, token: int, result: dict[str, object]) -> None:
        rec = self._recs.get(key)
        if rec is None or rec.token != token:
            raise StaleToken(key)
        if rec.result is not None:
            raise StaleToken(key)
        rec.result = result

    def abandon(self, key: str, token: int) -> None:
        """Release a key without a result, e.g. the payment was never sent."""
        rec = self._recs.get(key)
        if rec is not None and rec.token == token and rec.result is None:
            del self._recs[key]

    def sweep(self, now: dt.datetime) -> int:
        """Drop expired records. Returns how many were dropped."""
        dead = [k for k, r in self._recs.items() if r.expires <= now]
        for k in dead:
            del self._recs[k]
        return len(dead)

    def _take_token(self) -> int:
        t = self._next_token
        self._next_token += 1
        return t
