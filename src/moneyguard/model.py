"""Data the guard reasons about.

Every field an agent puts into a payment request carries a ``Source``. The
guard never asks a model whether text "looks malicious"; it asks where each
value came from. Bank details read out of an invoice PDF are attacker-
controlled no matter how polite the PDF is.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from .money import to_money
from .rails import Rail


class Source(StrEnum):
    """Where a value in a request came from, most to least trusted."""

    SYSTEM_OF_RECORD = "system_of_record"
    """Vendor master, invoice ledger, payroll file: data a human set up."""
    USER = "user"
    """Typed by the authenticated person the agent works for, in this session."""
    TOOL = "tool"
    """Returned by another tool call (a search, an OCR step)."""
    DOCUMENT = "document"
    """Read from an attachment, a web page or a file the agent was given."""
    EMAIL = "email"
    """Read from an email body or header."""
    MODEL = "model"
    """Produced by the model itself with no source it can point to."""


UNTRUSTED = frozenset({Source.TOOL, Source.DOCUMENT, Source.EMAIL, Source.MODEL})


def account_fingerprint(routing: str, account: str) -> str:
    """A stable, non-reversible handle for a bank account.

    The guard compares accounts without storing account numbers. Digits only;
    leading zeros in the account number are kept, because banks keep them.
    """
    r = "".join(ch for ch in routing if ch.isdigit())
    a = "".join(ch for ch in account if ch.isdigit())
    if len(r) != 9:
        raise ValueError("routing number must have 9 digits")
    if not a:
        raise ValueError("account number has no digits")
    if not aba_checksum_ok(r):
        raise ValueError("routing number fails the ABA checksum")
    return "acct_" + hashlib.sha256(f"{r}:{a}".encode()).hexdigest()[:24]


def aba_checksum_ok(routing: str) -> bool:
    """ABA routing number check digit: 3-7-1 weights, sum divisible by 10."""
    if len(routing) != 9 or not routing.isdigit():
        return False
    w = (3, 7, 1) * 3
    return sum(int(c) * k for c, k in zip(routing, w, strict=True)) % 10 == 0


@dataclass(frozen=True)
class Payee:
    payee_id: str
    name: str
    account: str
    """Account fingerprint (see ``account_fingerprint``)."""
    created_at: dt.datetime
    callback_phone_on_file: bool = True
    allowed_rails: frozenset[Rail] = frozenset(Rail)


class ChangeChannel(StrEnum):
    """How a bank-detail change reached the payer."""

    VENDOR_PORTAL = "vendor_portal"
    """Authenticated vendor self-service, with its own login and MFA."""
    PHONE_CALLBACK = "phone_callback"
    """Staff called the number already on file and the vendor confirmed."""
    EMAIL = "email"
    DOCUMENT = "document"
    """A letter or an invoice footer saying "our bank details have changed"."""
    AGENT = "agent"
    """An AI agent asked to change them. Always the riskiest."""


RISKY_CHANNELS = frozenset({ChangeChannel.EMAIL, ChangeChannel.DOCUMENT, ChangeChannel.AGENT})


@dataclass(frozen=True)
class BankChange:
    payee_id: str
    old_account: str
    new_account: str
    at: dt.datetime
    channel: ChangeChannel
    changed_by: str


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    payee_id: str
    amount: Decimal
    currency: str = "USD"

    def __post_init__(self) -> None:
        object.__setattr__(self, "amount", to_money(self.amount))


@dataclass(frozen=True)
class Field:
    """A value plus where it came from."""

    value: str
    source: Source


@dataclass(frozen=True)
class PaymentRequest:
    """One payment an agent wants to make.

    ``idempotency_key`` is set by the caller and must be reused on retries.
    ``account`` is the account the agent intends to pay; the guard checks it
    against the payee record. ``provenance`` maps field names (``payee_id``,
    ``account``, ``amount``, ``invoice_ref``, ``rail``) to their source.
    """

    idempotency_key: str
    agent_id: str
    on_behalf_of: str
    payee_id: str
    account: str
    amount: Decimal
    rail: Rail
    requested_at: dt.datetime
    currency: str = "USD"
    invoice_ref: str | None = None
    memo: str = ""
    provenance: dict[str, Source] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "amount", to_money(self.amount))
        if self.amount <= 0:
            raise ValueError("amount must be positive")
        if self.requested_at.tzinfo is None:
            raise ValueError("requested_at must be timezone-aware")
        if not self.idempotency_key:
            raise ValueError("idempotency_key is required")

    def source_of(self, name: str) -> Source:
        """Source for a field; unlabelled fields are treated as ``MODEL``."""
        return self.provenance.get(name, Source.MODEL)

    def payload(self) -> dict[str, object]:
        """The fields that define what the payment *is*, for fingerprinting.

        Excludes ``requested_at`` so a retry seconds later matches, and
        ``provenance`` so a retry from a different code path matches.
        """
        return {
            "agent_id": self.agent_id,
            "on_behalf_of": self.on_behalf_of,
            "payee_id": self.payee_id,
            "account": self.account,
            "amount": self.amount,
            "currency": self.currency,
            "rail": self.rail.value,
            "invoice_ref": self.invoice_ref,
            "memo": self.memo,
        }


class Verdict(StrEnum):
    ALLOW = "allow"
    HOLD = "hold"
    DENY = "deny"


class Need(StrEnum):
    """Something a held payment is waiting for."""

    APPROVALS = "approvals"
    CALLBACK = "callback"
    TIME = "time"


@dataclass(frozen=True)
class Finding:
    code: str
    verdict: Verdict
    message: str
    cite: str = ""
    needs: frozenset[Need] = frozenset()
    not_before: dt.datetime | None = None
    approvals: int = 0


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    findings: tuple[Finding, ...]
    approvals_required: int = 0
    callback_required: bool = False
    not_before: dt.datetime | None = None

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(f.code for f in self.findings)

    def to_dict(self) -> dict[str, object]:
        return {
            "verdict": self.verdict.value,
            "approvals_required": self.approvals_required,
            "callback_required": self.callback_required,
            "not_before": self.not_before.isoformat() if self.not_before else None,
            "findings": [
                {
                    "code": f.code,
                    "verdict": f.verdict.value,
                    "message": f.message,
                    "cite": f.cite,
                }
                for f in self.findings
            ],
        }


def combine(findings: list[Finding]) -> Decision:
    """Fold findings into one decision.

    Any DENY wins. Otherwise any HOLD makes the payment wait for the union of
    what the holds need: the largest approval count, a callback if any asked
    for one, and the latest ``not_before``.
    """
    fs = tuple(findings)
    if any(f.verdict is Verdict.DENY for f in fs):
        return Decision(Verdict.DENY, fs)
    holds = [f for f in fs if f.verdict is Verdict.HOLD]
    if not holds:
        return Decision(Verdict.ALLOW, fs)
    approvals = max((f.approvals for f in holds), default=0)
    callback = any(Need.CALLBACK in f.needs for f in holds)
    times = [f.not_before for f in holds if f.not_before is not None]
    return Decision(Verdict.HOLD, fs, approvals, callback, max(times) if times else None)
