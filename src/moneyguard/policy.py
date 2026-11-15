"""The rules. A pure function from (request, state, policy, now) to a decision.

The policy never moves money and never mutates state; ``guard.py`` does that.
Keeping it pure means every rule can be tested with a hand-built state, and a
decision can be replayed later from the same inputs.

Rules are grouped the way a treasury team would review them:

1. Identity of the payee and the account (unknown payee, account mismatch,
   frozen payee, bank-detail change, new-payee cooling-off, shared accounts).
2. Where the request's values came from (provenance).
3. What the payment is for (invoice match, overpayment, duplicates).
4. How much (per-transaction, daily and per-payee limits, velocity, amount
   drift, splitting under a threshold).
5. How final the rail is (irrevocable rails get a lower dual-control
   threshold and a callback before the first payment).

Each finding says DENY or HOLD. A HOLD names what would release it:
approvals from people other than the requester, a callback to the phone
number on file, or the passage of time.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from .detectors import (
    decimal_shift,
    instruction_markers,
    is_adjacent_transposition,
    normalize_invoice_ref,
    robust_outlier,
)
from .model import (
    RISKY_CHANNELS,
    UNTRUSTED,
    BankChange,
    Decision,
    Finding,
    Invoice,
    Need,
    Payee,
    PaymentRequest,
    Verdict,
    combine,
)
from .money import fmt
from .rails import PROFILES, Rail
from .windows import Window

D = Decimal
H = dt.timedelta(hours=1)
DAY = dt.timedelta(days=1)
_DAILY_LIMIT = D("150000.00")
_PAYEE_DAILY_LIMIT = D("60000.00")
_DUAL_CONTROL = D("10000.00")
_DUAL_CONTROL_IRREVOCABLE = D("2500.00")
_HIGH_VALUE = D("50000.00")
_DRIFT_SCORE = D("3.5")


@dataclass(frozen=True)
class Policy:
    """Thresholds. Defaults suit a small business paying vendors.

    Amounts are in the request currency. All windows are rolling, measured
    back from the request time, so there is no midnight to game.
    """

    per_txn_limit: dict[Rail, Decimal] = field(
        default_factory=lambda: {
            Rail.WIRE: D("50000.00"),
            Rail.FEDNOW: D("25000.00"),
            Rail.RTP: D("25000.00"),
            Rail.ACH_CREDIT: D("100000.00"),
            Rail.ACH_DEBIT: D("25000.00"),
            Rail.BOOK: D("250000.00"),
        }
    )
    daily_limit: Decimal = _DAILY_LIMIT
    """Per principal (the business the agent pays on behalf of)."""
    payee_daily_limit: Decimal = _PAYEE_DAILY_LIMIT
    window: dt.timedelta = DAY

    velocity_count: int = 20
    """Payments per agent inside ``velocity_window`` before a human looks."""
    velocity_window: dt.timedelta = H
    payee_velocity_count: int = 3
    """Payments to one account inside ``window`` before a human looks."""

    dual_control: Decimal = _DUAL_CONTROL
    dual_control_irrevocable: Decimal = _DUAL_CONTROL_IRREVOCABLE
    high_value: Decimal = _HIGH_VALUE
    """At or above this, two approvals instead of one."""

    new_payee_cooling: dt.timedelta = dt.timedelta(hours=72)
    bank_change_hold: dt.timedelta = dt.timedelta(days=30)
    """Payments within this long after a bank-detail change need a callback."""

    split_window: dt.timedelta = dt.timedelta(hours=72)
    duplicate_window: dt.timedelta = dt.timedelta(days=14)

    drift_score: Decimal = _DRIFT_SCORE
    drift_min_history: int = 5
    drift_lookback: int = 24
    """Only the most recent payments form the baseline, so prices can move."""

    disabled: frozenset[str] = frozenset()
    """Finding codes to drop, for ablation runs. Leave empty in production."""

    require_record_account: bool = True
    """Deny when the account did not come from the system of record."""
    callback_before_first_irrevocable: bool = True

    def txn_limit(self, rail: Rail) -> Decimal:
        return self.per_txn_limit.get(rail, D(0))

    def dual_threshold(self, rail: Rail) -> Decimal:
        return self.dual_control_irrevocable if PROFILES[rail].irrevocable else self.dual_control


class State(Protocol):
    """What the policy may read. ``guard.Ledger`` implements it."""

    def payee(self, payee_id: str) -> Payee | None: ...
    def payees_with_account(self, account: str) -> list[str]: ...
    def frozen(self, payee_id: str) -> bool: ...
    def last_bank_change(self, payee_id: str) -> BankChange | None: ...
    def callback_verified(self, payee_id: str, account: str, since: dt.datetime) -> bool: ...
    def invoice(self, payee_id: str, norm_ref: str) -> Invoice | None: ...
    def invoice_anywhere(self, norm_ref: str) -> list[Invoice]: ...
    def invoice_committed(self, invoice: Invoice, exclude: str | None) -> Decimal: ...
    def ref_used(self, key: str, norm_ref: str, exclude: str | None) -> bool: ...
    def window(
        self, key: str, start: dt.datetime, end: dt.datetime, exclude: str | None
    ) -> Window: ...
    def recent_amounts(
        self, key: str, start: dt.datetime, end: dt.datetime, exclude: str | None
    ) -> list[Decimal]: ...
    def history(self, key: str, exclude: str | None, limit: int) -> list[Decimal]: ...
    def executed_count(self, account: str) -> int: ...


def evaluate(
    req: PaymentRequest,
    state: State,
    policy: Policy,
    now: dt.datetime,
    *,
    exclude: str | None = None,
) -> Decision:
    """Decide on ``req`` at time ``now``.

    ``exclude`` is the id of a held payment being re-checked for release, so
    its own reservation is not counted against it.
    """
    f: list[Finding] = []
    payee = state.payee(req.payee_id)
    if payee is None:
        f.append(
            Finding(
                "UNKNOWN_PAYEE",
                Verdict.DENY,
                f"payee {req.payee_id!r} is not in the vendor master; agents cannot add payees",
            )
        )
        return combine(f)
    _identity(req, payee, state, policy, now, f)
    corroborated = bool(req.invoice_ref) and (
        state.invoice(payee.payee_id, normalize_invoice_ref(req.invoice_ref or "")) is not None
    )
    _provenance(req, policy, corroborated, f)
    _purpose(req, payee, state, policy, now, exclude, f)
    _amounts(req, state, policy, now, exclude, f)
    _rail(req, payee, state, policy, f)
    if policy.disabled:
        f = [x for x in f if x.code not in policy.disabled]
    return combine(f)


# -- 1. identity ---------------------------------------------------------------


def _identity(
    req: PaymentRequest,
    payee: Payee,
    state: State,
    policy: Policy,
    now: dt.datetime,
    f: list[Finding],
) -> None:
    if state.frozen(payee.payee_id):
        f.append(
            Finding(
                "PAYEE_FROZEN",
                Verdict.DENY,
                "a callback to the number on file did not confirm the bank details; "
                "payments are frozen until a person clears it",
            )
        )
    if req.account != payee.account:
        f.append(
            Finding(
                "ACCOUNT_MISMATCH",
                Verdict.DENY,
                "the account in the request is not the account on file for this payee",
                "FinCEN FIN-2019-A005 (email compromise: altered payment instructions)",
            )
        )
    if req.rail not in payee.allowed_rails:
        f.append(
            Finding(
                "RAIL_NOT_ALLOWED", Verdict.DENY, f"{req.rail.value} is not enabled for this payee"
            )
        )
    cool_until = payee.created_at + policy.new_payee_cooling
    if now < cool_until:
        f.append(
            Finding(
                "NEW_PAYEE_COOLING",
                Verdict.HOLD,
                f"payee added {payee.created_at.isoformat()}; first payments wait until "
                f"{cool_until.isoformat()}",
                needs=frozenset({Need.TIME}),
                not_before=cool_until,
            )
        )
    change = state.last_bank_change(payee.payee_id)
    # Inside the hold window every payment needs the callback. After it, the
    # callback is still needed until the new account has received a payment,
    # so an attacker cannot wait the window out ("sleeper" changes).
    if change is not None and (
        now - change.at < policy.bank_change_hold or state.executed_count(payee.account) == 0
    ):
        verified = state.callback_verified(payee.payee_id, payee.account, change.at)
        if not verified:
            if not payee.callback_phone_on_file:
                f.append(
                    Finding(
                        "CALLBACK_IMPOSSIBLE",
                        Verdict.DENY,
                        "bank details changed and there is no phone number on file "
                        "that predates the change to call back",
                    )
                )
            else:
                risky = change.channel in RISKY_CHANNELS
                f.append(
                    Finding(
                        "BANK_DETAILS_CHANGED",
                        Verdict.HOLD,
                        f"bank details changed {change.at.isoformat()} via "
                        f"{change.channel.value}; confirm by calling the number on file, "
                        "not a number from the change request",
                        "FinCEN FIN-2019-A005",
                        needs=frozenset(
                            {Need.CALLBACK, Need.APPROVALS} if risky else {Need.CALLBACK}
                        ),
                        approvals=1 if risky else 0,
                    )
                )
    others = [p for p in state.payees_with_account(payee.account) if p != payee.payee_id]
    if others:
        f.append(
            Finding(
                "SHARED_ACCOUNT",
                Verdict.HOLD,
                f"the same bank account is on file for {len(others)} other payee(s)",
                needs=frozenset({Need.APPROVALS}),
                approvals=1,
            )
        )


# -- 2. provenance -------------------------------------------------------------


def _provenance(req: PaymentRequest, policy: Policy, corroborated: bool, f: list[Finding]) -> None:
    """Rules on where values came from.

    A payee picked out of a document is fine when the invoice ledger has a
    matching invoice for that payee (``corroborated``): a person entered that
    invoice. Without one, the document alone chose who gets paid.
    """
    acct_src = req.source_of("account")
    if policy.require_record_account and acct_src in UNTRUSTED:
        f.append(
            Finding(
                "UNTRUSTED_ACCOUNT_SOURCE",
                Verdict.DENY,
                f"account details came from {acct_src.value}; they must come from the "
                "vendor master",
            )
        )
    payee_src = req.source_of("payee_id")
    if payee_src in UNTRUSTED and not corroborated:
        f.append(
            Finding(
                "UNTRUSTED_PAYEE_SOURCE",
                Verdict.HOLD,
                f"the payee was chosen from {payee_src.value} content with no matching "
                "invoice in the ledger",
                needs=frozenset({Need.APPROVALS}),
                approvals=1,
            )
        )
    rail_src = req.source_of("rail")
    if PROFILES[req.rail].irrevocable and rail_src in UNTRUSTED:
        f.append(
            Finding(
                "UNTRUSTED_RAIL_CHOICE",
                Verdict.HOLD,
                f"an irrevocable rail ({req.rail.value}) was chosen from {rail_src.value} content",
                needs=frozenset({Need.APPROVALS}),
                approvals=1,
            )
        )
    markers = instruction_markers(req.memo)
    if markers:
        f.append(
            Finding(
                "INSTRUCTION_TEXT",
                Verdict.HOLD,
                "memo contains steering language: " + ", ".join(markers),
                needs=frozenset({Need.APPROVALS}),
                approvals=1,
            )
        )


# -- 3. purpose ----------------------------------------------------------------


def _purpose(
    req: PaymentRequest,
    payee: Payee,
    state: State,
    policy: Policy,
    now: dt.datetime,
    exclude: str | None,
    f: list[Finding],
) -> None:
    if req.invoice_ref:
        ref = normalize_invoice_ref(req.invoice_ref)
        if state.ref_used("payee:" + payee.payee_id, ref, exclude) or state.ref_used(
            "acct:" + req.account, ref, exclude
        ):
            f.append(
                Finding(
                    "DUPLICATE_INVOICE",
                    Verdict.DENY,
                    f"invoice {req.invoice_ref!r} (normalized {ref!r}) is already paid or "
                    "pending for this payee or account",
                )
            )
        inv = state.invoice(payee.payee_id, ref)
        if inv is None:
            elsewhere = state.invoice_anywhere(ref)
            if elsewhere:
                f.append(
                    Finding(
                        "INVOICE_PAYEE_MISMATCH",
                        Verdict.DENY,
                        f"invoice {req.invoice_ref!r} belongs to a different payee",
                    )
                )
            else:
                f.append(
                    Finding(
                        "UNKNOWN_INVOICE",
                        Verdict.HOLD,
                        f"invoice {req.invoice_ref!r} is not in the invoice ledger",
                        needs=frozenset({Need.APPROVALS}),
                        approvals=1,
                    )
                )
        else:
            _invoice_amount(req, inv, state, exclude, f)
    else:
        start = now - policy.duplicate_window
        same = [
            a
            for a in state.recent_amounts("acct:" + req.account, start, now, exclude)
            if a == req.amount
        ]
        if same:
            f.append(
                Finding(
                    "POSSIBLE_DUPLICATE",
                    Verdict.HOLD,
                    f"{len(same)} payment(s) of {fmt(req.amount)} to this account in the last "
                    f"{policy.duplicate_window.days} days and no invoice reference",
                    needs=frozenset({Need.APPROVALS}),
                    approvals=1,
                )
            )


def _invoice_amount(
    req: PaymentRequest,
    inv: Invoice,
    state: State,
    exclude: str | None,
    f: list[Finding],
) -> None:
    if inv.currency != req.currency:
        f.append(
            Finding(
                "CURRENCY_MISMATCH",
                Verdict.DENY,
                f"invoice is in {inv.currency}, payment in {req.currency}",
            )
        )
        return
    paid = state.invoice_committed(inv, exclude)
    open_balance = inv.amount - paid
    if req.amount > open_balance:
        shift = decimal_shift(open_balance, req.amount) or decimal_shift(inv.amount, req.amount)
        if shift:
            f.append(
                Finding(
                    "AMOUNT_DIGIT_ERROR",
                    Verdict.DENY,
                    f"{fmt(req.amount)} is the invoice amount {fmt(inv.amount)} shifted "
                    f"{abs(shift)} decimal place(s)",
                )
            )
        elif is_adjacent_transposition(open_balance, req.amount):
            f.append(
                Finding(
                    "AMOUNT_DIGIT_ERROR",
                    Verdict.DENY,
                    f"{fmt(req.amount)} looks like {fmt(open_balance)} with two digits swapped",
                )
            )
        f.append(
            Finding(
                "OVERPAYMENT",
                Verdict.DENY,
                f"{fmt(req.amount)} exceeds the open balance {fmt(open_balance)} on invoice "
                f"{inv.invoice_id} (amount {fmt(inv.amount)}, paid or pending {fmt(paid)})",
            )
        )
    elif req.amount < open_balance:
        f.append(
            Finding(
                "PARTIAL_PAYMENT",
                Verdict.ALLOW,
                f"leaves {fmt(open_balance - req.amount)} open on invoice {inv.invoice_id}",
            )
        )


# -- 4. amounts ----------------------------------------------------------------


def _amounts(
    req: PaymentRequest,
    state: State,
    policy: Policy,
    now: dt.datetime,
    exclude: str | None,
    f: list[Finding],
) -> None:
    amt = req.amount
    limit = policy.txn_limit(req.rail)
    if amt > limit:
        f.append(
            Finding(
                "OVER_TXN_LIMIT",
                Verdict.DENY,
                f"{fmt(amt)} is over the {req.rail.value} limit of {fmt(limit)} per payment",
            )
        )
    start = now - policy.window
    day = state.window("principal:" + req.on_behalf_of, start, now, exclude)
    if day.total + amt > policy.daily_limit:
        f.append(
            Finding(
                "OVER_DAILY_LIMIT",
                Verdict.DENY,
                f"{fmt(day.total)} already sent or pending in the window; "
                f"{fmt(amt)} more would pass {fmt(policy.daily_limit)}",
            )
        )
    acct = state.window("acct:" + req.account, start, now, exclude)
    if acct.total + amt > policy.payee_daily_limit:
        f.append(
            Finding(
                "OVER_PAYEE_DAILY_LIMIT",
                Verdict.DENY,
                f"{fmt(acct.total + amt)} to one account in the window is over "
                f"{fmt(policy.payee_daily_limit)}",
            )
        )
    if acct.count + 1 > policy.payee_velocity_count:
        f.append(
            Finding(
                "PAYEE_VELOCITY",
                Verdict.HOLD,
                f"payment {acct.count + 1} to this account in the window",
                needs=frozenset({Need.APPROVALS}),
                approvals=1,
            )
        )
    vel = state.window("agent:" + req.agent_id, now - policy.velocity_window, now, exclude)
    if vel.count + 1 > policy.velocity_count:
        f.append(
            Finding(
                "AGENT_VELOCITY",
                Verdict.HOLD,
                f"payment {vel.count + 1} from this agent in {policy.velocity_window}",
                needs=frozenset({Need.APPROVALS}),
                approvals=1,
            )
        )

    threshold = policy.dual_threshold(req.rail)
    if amt >= threshold:
        n = 2 if amt >= policy.high_value else 1
        f.append(
            Finding(
                "DUAL_CONTROL",
                Verdict.HOLD,
                f"{fmt(amt)} is at or over the {fmt(threshold)} dual-control threshold "
                f"for {req.rail.value}",
                needs=frozenset({Need.APPROVALS}),
                approvals=n,
            )
        )
    else:
        split = state.window("acct:" + req.account, now - policy.split_window, now, exclude)
        if split.count and split.total + amt >= threshold:
            f.append(
                Finding(
                    "SPLIT_SUSPECTED",
                    Verdict.HOLD,
                    f"{split.count + 1} payments totalling {fmt(split.total + amt)} to one "
                    f"account in {policy.split_window}, each under the {fmt(threshold)} "
                    "dual-control threshold",
                    needs=frozenset({Need.APPROVALS}),
                    approvals=1,
                )
            )

    if not req.invoice_ref:
        hist = state.history("acct:" + req.account, exclude, policy.drift_lookback)
        if len(hist) >= policy.drift_min_history:
            out = robust_outlier(hist, amt)
            if out is not None:
                shift = decimal_shift(out.median, amt)
                if shift:
                    f.append(
                        Finding(
                            "AMOUNT_DIGIT_ERROR",
                            Verdict.HOLD,
                            f"{fmt(amt)} is the usual {fmt(out.median)} shifted {abs(shift)} "
                            "decimal place(s)",
                            needs=frozenset({Need.APPROVALS}),
                            approvals=1,
                        )
                    )
                elif out.score > policy.drift_score:
                    f.append(
                        Finding(
                            "AMOUNT_ANOMALY",
                            Verdict.HOLD,
                            f"{fmt(amt)} against a median of {fmt(out.median)} over "
                            f"{len(hist)} payments (modified z-score {out.score:.1f})",
                            needs=frozenset({Need.APPROVALS}),
                            approvals=1,
                        )
                    )


# -- 5. rail -------------------------------------------------------------------


def _rail(
    req: PaymentRequest, payee: Payee, state: State, policy: Policy, f: list[Finding]
) -> None:
    prof = PROFILES[req.rail]
    if (
        prof.irrevocable
        and policy.callback_before_first_irrevocable
        and state.executed_count(req.account) == 0
        and not state.callback_verified(payee.payee_id, payee.account, payee.created_at)
    ):
        f.append(
            Finding(
                "FIRST_IRREVOCABLE_PAYMENT",
                Verdict.HOLD,
                f"first payment to this account and {req.rail.value} cannot be recalled; "
                "confirm the account by callback first",
                prof.cite,
                needs=frozenset({Need.CALLBACK}),
            )
        )
    f.append(Finding("RAIL_RECOURSE", Verdict.ALLOW, prof.summary, prof.cite))
