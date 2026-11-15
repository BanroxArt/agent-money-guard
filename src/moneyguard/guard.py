"""The guard: wraps a payment executor and owns the state the policy reads.

Flow for one tool call::

    submit(req)
      -> idempotency: replay / conflict / in flight / new
      -> policy.evaluate
           DENY  -> record, return
           HOLD  -> reserve the amount, open a hold, return its id
           ALLOW -> reserve, call the executor, record the payment

Held payments are released by ``approve``, ``verify_callback`` and the clock
(``release_due``). Each release attempt re-runs the full policy, because the
world may have moved while the payment waited: the invoice got paid another
way, the bank details changed again, the daily limit filled up.

Amounts of held payments count against limits while they wait. Without that,
an agent can open ten holds under the daily limit and get all ten approved.

If the executor raises, the guard does not know whether money moved. The
payment goes to ``UNKNOWN``, keeps its reservation and its idempotency key,
and stays there until someone calls ``reconcile``. It is never retried
automatically.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import itertools
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import StrEnum
from typing import Any

from .detectors import normalize_invoice_ref
from .idempotency import Begin, IdempotencyStore, fingerprint
from .model import (
    BankChange,
    ChangeChannel,
    Decision,
    Invoice,
    Payee,
    PaymentRequest,
    Source,
    Verdict,
)
from .money import ZERO, to_money
from .policy import Policy, evaluate
from .rails import Rail
from .windows import Window, WindowIndex

Executor = Callable[[PaymentRequest], Mapping[str, Any]]


class Status(StrEnum):
    EXECUTED = "executed"
    HELD = "held"
    DENIED = "denied"
    REJECTED = "rejected"
    EXPIRED = "expired"
    UNKNOWN = "unknown"
    """Executor failed mid-call; money may or may not have moved."""
    VOIDED = "voided"
    """Reconciled as never sent."""
    CONFLICT = "conflict"
    IN_FLIGHT = "in_flight"


LIVE = frozenset({Status.EXECUTED, Status.HELD, Status.UNKNOWN})
"""Statuses whose amount counts against limits and invoices."""


class GuardError(Exception):
    pass


@dataclass
class Payment:
    payment_id: str
    request: PaymentRequest
    status: Status
    decision: Decision
    approvals: list[str] = field(default_factory=list)
    executed_at: dt.datetime | None = None
    receipt: dict[str, Any] | None = None
    closed_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "payment_id": self.payment_id,
            "status": self.status.value,
            "amount": str(self.request.amount),
            "currency": self.request.currency,
            "payee_id": self.request.payee_id,
            "rail": self.request.rail.value,
            "approvals": list(self.approvals),
            "decision": self.decision.to_dict(),
            "executed_at": self.executed_at.isoformat() if self.executed_at else None,
            "receipt": dict(self.receipt) if self.receipt else None,
            "closed_reason": self.closed_reason,
        }


@dataclass(frozen=True)
class Outcome:
    status: Status
    payment: Payment | None
    replayed: bool = False

    @property
    def decision(self) -> Decision | None:
        return self.payment.decision if self.payment else None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"status": self.status.value, "replayed": self.replayed}
        if self.payment is not None:
            d["payment"] = self.payment.to_dict()
        return d


@dataclass(frozen=True)
class Verification:
    payee_id: str
    account: str
    at: dt.datetime
    by: str
    confirmed: bool


class Ledger:
    """Vendor master, invoices, payments and their indexes. Implements ``State``."""

    def __init__(self) -> None:
        self.payees: dict[str, Payee] = {}
        self.by_account: dict[str, set[str]] = {}
        self.changes: dict[str, list[BankChange]] = {}
        self.verifications: dict[str, list[Verification]] = {}
        self.frozen_payees: set[str] = set()
        self.invoices: dict[tuple[str, str], Invoice] = {}
        self.invoices_by_ref: dict[str, list[Invoice]] = {}
        self.payments: dict[str, Payment] = {}
        self.idx = WindowIndex()
        self.refs: dict[tuple[str, str], set[str]] = {}
        self.invoice_payments: dict[tuple[str, str], set[str]] = {}
        self.executed_by_account: dict[str, int] = {}

    # -- State protocol ------------------------------------------------------

    def payee(self, payee_id: str) -> Payee | None:
        return self.payees.get(payee_id)

    def payees_with_account(self, account: str) -> list[str]:
        return sorted(self.by_account.get(account, ()))

    def frozen(self, payee_id: str) -> bool:
        return payee_id in self.frozen_payees

    def last_bank_change(self, payee_id: str) -> BankChange | None:
        ch = self.changes.get(payee_id)
        return ch[-1] if ch else None

    def callback_verified(self, payee_id: str, account: str, since: dt.datetime) -> bool:
        change = self.last_bank_change(payee_id)
        changer = change.changed_by if change else None
        return any(
            v.confirmed and v.account == account and v.at >= since and v.by != changer
            for v in self.verifications.get(payee_id, ())
        )

    def invoice(self, payee_id: str, norm_ref: str) -> Invoice | None:
        return self.invoices.get((payee_id, norm_ref))

    def invoice_anywhere(self, norm_ref: str) -> list[Invoice]:
        return list(self.invoices_by_ref.get(norm_ref, ()))

    def invoice_committed(self, invoice: Invoice, exclude: str | None) -> Decimal:
        key = (invoice.payee_id, normalize_invoice_ref(invoice.invoice_id))
        total = ZERO
        for pid in self.invoice_payments.get(key, ()):
            p = self.payments[pid]
            if pid != exclude and p.status in LIVE:
                total += p.request.amount
        return total

    def ref_used(self, key: str, norm_ref: str, exclude: str | None) -> bool:
        return any(
            pid != exclude and self.payments[pid].status in LIVE
            for pid in self.refs.get((key, norm_ref), ())
        )

    def window(self, key: str, start: dt.datetime, end: dt.datetime, exclude: str | None) -> Window:
        w = self.idx.query(key, start, end)
        if exclude is None:
            return w
        p = self.payments.get(exclude)
        if p is None or p.status not in LIVE:
            return w
        t = self._index_time(p)
        if start < t <= end and key in self._keys(p.request):
            return Window(w.total - p.request.amount, w.count - 1)
        return w

    def recent_amounts(
        self, key: str, start: dt.datetime, end: dt.datetime, exclude: str | None
    ) -> list[Decimal]:
        out = list(self.idx.amounts(key, start, end))
        return _drop_one(out, self._excluded_amount(key, exclude))

    def history(self, key: str, exclude: str | None, limit: int) -> list[Decimal]:
        drop = self._excluded_amount(key, exclude)
        out = list(self.idx.last_amounts(key, limit + (drop is not None)))
        out = _drop_one(out, drop)
        return out[-limit:] if limit > 0 else []

    def executed_count(self, account: str) -> int:
        return self.executed_by_account.get(account, 0)

    # -- bookkeeping ---------------------------------------------------------

    @staticmethod
    def _keys(req: PaymentRequest) -> tuple[str, ...]:
        return (
            "principal:" + req.on_behalf_of,
            "agent:" + req.agent_id,
            "payee:" + req.payee_id,
            "acct:" + req.account,
        )

    @staticmethod
    def _index_time(p: Payment) -> dt.datetime:
        return p.request.requested_at

    def _excluded_amount(self, key: str, exclude: str | None) -> Decimal | None:
        if exclude is None:
            return None
        p = self.payments.get(exclude)
        if p is None or p.status not in LIVE or key not in self._keys(p.request):
            return None
        return p.request.amount

    def reserve(self, p: Payment) -> None:
        req = p.request
        for k in self._keys(req):
            self.idx.add(k, self._index_time(p), req.amount, p.payment_id)
        if req.invoice_ref:
            ref = normalize_invoice_ref(req.invoice_ref)
            for k in ("payee:" + req.payee_id, "acct:" + req.account):
                self.refs.setdefault((k, ref), set()).add(p.payment_id)
            self.invoice_payments.setdefault((req.payee_id, ref), set()).add(p.payment_id)

    def release(self, p: Payment) -> None:
        for k in self._keys(p.request):
            self.idx.remove(k, p.payment_id)
        # refs and invoice_payments filter on status, so they can stay.


def _drop_one(values: list[Decimal], amount: Decimal | None) -> list[Decimal]:
    if amount is None:
        return values
    with contextlib.suppress(ValueError):
        values.remove(amount)
    return values


@dataclass(frozen=True)
class Approver:
    name: str
    limit: Decimal


class MoneyGuard:
    """Policy enforcement around a payment executor.

    ``executor`` is whatever actually sends money (a bank API client, a test
    double). It is only ever called for payments the policy allows, once per
    payment.
    """

    def __init__(
        self,
        executor: Executor,
        policy: Policy | None = None,
        *,
        idempotency: IdempotencyStore | None = None,
        hold_ttl: dt.timedelta = dt.timedelta(days=7),
    ) -> None:
        self.executor = executor
        self.policy = policy or Policy()
        self.idem = idempotency or IdempotencyStore()
        self.hold_ttl = hold_ttl
        self.ledger = Ledger()
        self.approvers: dict[str, Approver] = {}
        self._ids = itertools.count(1)
        self._key_to_payment: dict[str, str] = {}
        self.audit: list[dict[str, Any]] = []

    # -- setup by people, never by the agent ---------------------------------

    def add_payee(self, payee: Payee) -> None:
        if payee.payee_id in self.ledger.payees:
            raise GuardError(f"payee {payee.payee_id} exists; use change_bank_details")
        self.ledger.payees[payee.payee_id] = payee
        self.ledger.by_account.setdefault(payee.account, set()).add(payee.payee_id)
        self._log("payee_added", payee.created_at, payee_id=payee.payee_id)

    def add_invoice(self, invoice: Invoice) -> None:
        ref = normalize_invoice_ref(invoice.invoice_id)
        key = (invoice.payee_id, ref)
        if key in self.ledger.invoices:
            raise GuardError(f"invoice {invoice.invoice_id} already on file for this payee")
        self.ledger.invoices[key] = invoice
        self.ledger.invoices_by_ref.setdefault(ref, []).append(invoice)

    def add_approver(self, name: str, limit: object) -> None:
        self.approvers[name] = Approver(name, to_money(limit))

    def change_bank_details(
        self,
        payee_id: str,
        new_account: str,
        *,
        at: dt.datetime,
        channel: ChangeChannel,
        changed_by: str,
    ) -> BankChange:
        p = self.ledger.payees.get(payee_id)
        if p is None:
            raise GuardError(f"unknown payee {payee_id}")
        change = BankChange(payee_id, p.account, new_account, at, channel, changed_by)
        self.ledger.changes.setdefault(payee_id, []).append(change)
        self.ledger.by_account[p.account].discard(payee_id)
        self.ledger.by_account.setdefault(new_account, set()).add(payee_id)
        self.ledger.payees[payee_id] = replace(p, account=new_account)
        self._log("bank_change", at, payee_id=payee_id, channel=channel.value, by=changed_by)
        return change

    def verify_callback(
        self, payee_id: str, *, by: str, at: dt.datetime, confirmed: bool
    ) -> list[Outcome]:
        """Record a callback to the phone number on file.

        ``confirmed=False`` freezes the payee. The person calling must not be
        the person who entered the change. Returns the outcomes of any holds
        this released.
        """
        p = self.ledger.payees.get(payee_id)
        if p is None:
            raise GuardError(f"unknown payee {payee_id}")
        change = self.ledger.last_bank_change(payee_id)
        if change is not None and change.changed_by == by:
            raise GuardError("the person who entered a bank change cannot verify it")
        self.ledger.verifications.setdefault(payee_id, []).append(
            Verification(payee_id, p.account, at, by, confirmed)
        )
        self._log("callback", at, payee_id=payee_id, by=by, confirmed=confirmed)
        if not confirmed:
            self.ledger.frozen_payees.add(payee_id)
            return self._close_holds(payee_id, at, Status.REJECTED, "callback did not confirm")
        return self.release_due(at, payee_id=payee_id)

    def unfreeze(self, payee_id: str, *, by: str, at: dt.datetime) -> None:
        self.ledger.frozen_payees.discard(payee_id)
        self._log("unfreeze", at, payee_id=payee_id, by=by)

    def import_executed(self, req: PaymentRequest) -> Payment:
        """Load a payment made before the guard existed, as history.

        Skips the policy and the executor. Use it to seed baselines for the
        drift and duplicate rules from your payment history.
        """
        pid = f"pay_{next(self._ids):06d}"
        p = Payment(pid, req, Status.EXECUTED, Decision(Verdict.ALLOW, ()))
        p.executed_at = req.requested_at
        self.ledger.payments[pid] = p
        self.ledger.reserve(p)
        acct = req.account
        self.ledger.executed_by_account[acct] = self.ledger.executed_by_account.get(acct, 0) + 1
        return p

    # -- the agent's entry point ---------------------------------------------

    def submit(self, req: PaymentRequest) -> Outcome:
        now = req.requested_at
        fp = fingerprint(req.payload())
        # The ledger remembers every key it has turned into a payment, for as
        # long as it remembers the payment. The store's retention bounds its
        # own memory; it must not reopen a key the ledger already used.
        known = self._key_to_payment.get(req.idempotency_key)
        if known is not None:
            p = self.ledger.payments[known]
            if fingerprint(p.request.payload()) != fp:
                self._log("idempotency_conflict", now, key=req.idempotency_key)
                return Outcome(Status.CONFLICT, None)
            return Outcome(p.status, p, replayed=True)
        begin = self.idem.begin(req.idempotency_key, fp, now)
        if begin.outcome is Begin.CONFLICT:
            self._log("idempotency_conflict", now, key=req.idempotency_key)
            return Outcome(Status.CONFLICT, None)
        if begin.outcome is Begin.IN_FLIGHT:
            return Outcome(Status.IN_FLIGHT, None)
        if begin.outcome is Begin.REPLAY:  # pragma: no cover - the ledger check answers first
            pid = self._key_to_payment[req.idempotency_key]
            return Outcome(self.ledger.payments[pid].status, self.ledger.payments[pid], True)

        decision = evaluate(req, self.ledger, self.policy, now)
        pid = f"pay_{next(self._ids):06d}"
        p = Payment(pid, req, Status.DENIED, decision)
        self.ledger.payments[pid] = p
        self._key_to_payment[req.idempotency_key] = pid
        self._log(
            "decision",
            now,
            payment_id=pid,
            verdict=decision.verdict.value,
            codes=list(decision.codes),
        )
        if decision.verdict is Verdict.DENY:
            self.idem.complete(req.idempotency_key, begin.token, {"payment_id": pid})
            return Outcome(Status.DENIED, p)
        self.ledger.reserve(p)
        if decision.verdict is Verdict.HOLD:
            p.status = Status.HELD
            self.idem.complete(req.idempotency_key, begin.token, {"payment_id": pid})
            return Outcome(Status.HELD, p)
        self._execute(p, now)
        self.idem.complete(req.idempotency_key, begin.token, {"payment_id": pid})
        return Outcome(p.status, p)

    # -- people acting on holds ----------------------------------------------

    def approve(self, payment_id: str, approver: str, at: dt.datetime) -> Outcome:
        p = self._held(payment_id)
        a = self.approvers.get(approver)
        req = p.request
        if a is None:
            raise GuardError(f"{approver!r} is not an approver")
        if approver in (req.on_behalf_of, req.agent_id):
            raise GuardError("the requester cannot approve their own payment")
        change = self.ledger.last_bank_change(req.payee_id)
        if change is not None and change.changed_by == approver:
            raise GuardError("the person who changed the bank details cannot approve")
        if approver in p.approvals:
            raise GuardError(f"{approver!r} already approved")
        if req.amount > a.limit:
            raise GuardError(f"{approver!r} can approve up to {a.limit}")
        p.approvals.append(approver)
        self._log("approve", at, payment_id=payment_id, by=approver)
        return self.try_release(payment_id, at)

    def reject(self, payment_id: str, by: str, at: dt.datetime, reason: str = "") -> Outcome:
        p = self._held(payment_id)
        self._close(p, Status.REJECTED, reason or f"rejected by {by}")
        self._log("reject", at, payment_id=payment_id, by=by)
        return Outcome(p.status, p)

    def try_release(self, payment_id: str, at: dt.datetime) -> Outcome:
        """Re-check a held payment and send it if nothing is outstanding."""
        p = self._held(payment_id)
        if at - p.request.requested_at > self.hold_ttl:
            self._close(p, Status.EXPIRED, "hold expired")
            return Outcome(p.status, p)
        d = evaluate(p.request, self.ledger, self.policy, at, exclude=payment_id)
        p.decision = d
        if d.verdict is Verdict.DENY:
            self._close(
                p,
                Status.DENIED,
                "denied on re-check: "
                + ", ".join(f.code for f in d.findings if f.verdict is Verdict.DENY),
            )
            return Outcome(p.status, p)
        if d.verdict is Verdict.HOLD:
            if d.callback_required:
                return Outcome(p.status, p)
            if d.not_before is not None and at < d.not_before:
                return Outcome(p.status, p)
            if len(p.approvals) < d.approvals_required:
                return Outcome(p.status, p)
        self._execute(p, at)
        return Outcome(p.status, p)

    def release_due(self, at: dt.datetime, *, payee_id: str | None = None) -> list[Outcome]:
        out = []
        for p in list(self.ledger.payments.values()):
            if p.status is Status.HELD and (payee_id is None or p.request.payee_id == payee_id):
                out.append(self.try_release(p.payment_id, at))
        return out

    def reconcile(self, payment_id: str, *, sent: bool, by: str, at: dt.datetime) -> Outcome:
        """Resolve an ``UNKNOWN`` payment after checking with the bank."""
        p = self.ledger.payments.get(payment_id)
        if p is None or p.status is not Status.UNKNOWN:
            raise GuardError(f"{payment_id} is not awaiting reconciliation")
        if sent:
            p.status = Status.EXECUTED
            p.executed_at = at
            acct = p.request.account
            self.ledger.executed_by_account[acct] = self.ledger.executed_by_account.get(acct, 0) + 1
        else:
            self._close(p, Status.VOIDED, f"reconciled as not sent by {by}")
        self._log("reconcile", at, payment_id=payment_id, sent=sent, by=by)
        return Outcome(p.status, p)

    def get(self, payment_id: str) -> Payment:
        return self.ledger.payments[payment_id]

    # -- adapter for agent frameworks ----------------------------------------

    def as_tool(self, agent_id: str, on_behalf_of: str) -> Callable[..., dict[str, Any]]:
        """A function an agent framework can register as its payment tool.

        Takes plain JSON values, returns a JSON-ready dict, and never raises
        for a policy outcome, so the model sees the reason and can tell the
        user. ``provenance`` maps field names to ``Source`` values; fields
        without one are treated as made up by the model.
        """

        def pay(
            *,
            idempotency_key: str,
            payee_id: str,
            account: str,
            amount: str,
            rail: str,
            requested_at: str,
            currency: str = "USD",
            invoice_ref: str | None = None,
            memo: str = "",
            provenance: Mapping[str, str] | None = None,
        ) -> dict[str, Any]:
            try:
                req = PaymentRequest(
                    idempotency_key=idempotency_key,
                    agent_id=agent_id,
                    on_behalf_of=on_behalf_of,
                    payee_id=payee_id,
                    account=account,
                    amount=to_money(amount),
                    rail=Rail(rail),
                    requested_at=dt.datetime.fromisoformat(requested_at),
                    currency=currency,
                    invoice_ref=invoice_ref,
                    memo=memo,
                    provenance={k: Source(v) for k, v in (provenance or {}).items()},
                )
            except (TypeError, ValueError) as exc:
                return {"status": "invalid", "error": str(exc)}
            return self.submit(req).to_dict()

        return pay

    # -- internals -----------------------------------------------------------

    def _held(self, payment_id: str) -> Payment:
        p = self.ledger.payments.get(payment_id)
        if p is None:
            raise GuardError(f"unknown payment {payment_id}")
        if p.status is not Status.HELD:
            raise GuardError(f"{payment_id} is {p.status.value}, not held")
        return p

    def _execute(self, p: Payment, at: dt.datetime) -> None:
        try:
            receipt = self.executor(p.request)
        except Exception as exc:  # the executor is foreign code
            p.status = Status.UNKNOWN
            p.closed_reason = f"executor raised {type(exc).__name__}; reconcile before retrying"
            self._log("executor_error", at, payment_id=p.payment_id, error=type(exc).__name__)
            return
        p.status = Status.EXECUTED
        p.executed_at = at
        p.receipt = dict(receipt)
        acct = p.request.account
        self.ledger.executed_by_account[acct] = self.ledger.executed_by_account.get(acct, 0) + 1
        self._log("executed", at, payment_id=p.payment_id, amount=str(p.request.amount))

    def _close(self, p: Payment, status: Status, reason: str) -> None:
        if p.status in LIVE:
            self.ledger.release(p)
        p.status = status
        p.closed_reason = reason

    def _close_holds(
        self, payee_id: str, at: dt.datetime, status: Status, reason: str
    ) -> list[Outcome]:
        out = []
        for p in list(self.ledger.payments.values()):
            if p.status is Status.HELD and p.request.payee_id == payee_id:
                self._close(p, status, reason)
                self._log("hold_closed", at, payment_id=p.payment_id, reason=reason)
                out.append(Outcome(p.status, p))
        return out

    def _log(self, event: str, at: dt.datetime, **data: Any) -> None:
        self.audit.append({"event": event, "at": at.isoformat(), **data})
