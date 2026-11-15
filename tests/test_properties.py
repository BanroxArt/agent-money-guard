"""Random operation sequences against the guard, checking the invariants that
should hold no matter what the agent or the staff do."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from support import ACCT_A, ACCT_B, ACCT_EVIL, T0, make_guard, req

from moneyguard import (
    ChangeChannel,
    GuardError,
    PaymentRequest,
    Policy,
    Rail,
    Source,
    Status,
    normalize_invoice_ref,
)

H = dt.timedelta(hours=1)

submit = st.tuples(
    st.just("submit"),
    st.sampled_from(["V1", "V2"]),
    st.sampled_from(["on_file", "on_file", "on_file", "evil", "other"]),
    st.sampled_from(
        ["300.00", "1000.00", "2600.00", "4000.00", "9500.00", "12000.00", "26000.00", "1000.01"]
    ),
    st.sampled_from([Rail.ACH_CREDIT, Rail.WIRE, Rail.FEDNOW]),
    st.sampled_from([None, "INV-1001", "inv 1001", "INV-2001", "INV-9999"]),
    st.sampled_from(["k1", "k2", "k3", "k4", "k5", "k6"]),
    st.sampled_from([Source.SYSTEM_OF_RECORD, Source.SYSTEM_OF_RECORD, Source.DOCUMENT]),
)
approve = st.tuples(
    st.just("approve"),
    st.integers(0, 20),
    st.sampled_from(["approver_a", "approver_b", "junior", "ap_clerk"]),
)
change = st.tuples(
    st.just("change"), st.sampled_from(["V1", "V2"]), st.sampled_from(list(ChangeChannel))
)
callback = st.tuples(
    st.just("callback"), st.sampled_from(["V1", "V2"]), st.sampled_from([True, True, True, False])
)
tick = st.tuples(st.just("tick"), st.sampled_from([1, 5, 24, 80]))
program = st.lists(
    st.one_of(submit, submit, submit, approve, approve, change, callback, tick, tick),
    min_size=5,
    max_size=60,
)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(program)
def test_invariants(ops: list[tuple[Any, ...]]) -> None:
    # Drift is switched off here so more payments get through to exercise the
    # other invariants; it has its own tests.
    pol = Policy(daily_limit=Decimal("40000.00"), drift_min_history=10_000)
    g, rec = make_guard(pol)
    g.add_approver("ap_clerk", "1000000")
    sent_meta: list[tuple[PaymentRequest, dt.datetime, str, bool]] = []
    clock = [T0]
    original = rec.__call__

    def spy(r: PaymentRequest) -> dict[str, Any]:
        payee = g.ledger.payee(r.payee_id)
        assert payee is not None
        sent_meta.append((r, clock[0], payee.account, g.ledger.frozen(r.payee_id)))
        return original(r)

    g.executor = spy
    for op in ops:
        kind = op[0]
        try:
            if kind == "submit":
                _, payee, acct, amount, rail, ref, key, src = op
                on_file = g.ledger.payees[payee].account
                account = {
                    "on_file": on_file,
                    "evil": ACCT_EVIL,
                    "other": ACCT_B if payee == "V1" else ACCT_A,
                }[acct]
                g.submit(
                    req(
                        key,
                        payee=payee,
                        account=account,
                        amount=amount,
                        rail=rail,
                        ref=ref,
                        at=clock[0],
                        prov={"account": src},
                    )
                )
            elif kind == "approve":
                held = [p for p in g.ledger.payments.values() if p.status is Status.HELD]
                if held:
                    g.approve(held[op[1] % len(held)].payment_id, op[2], clock[0])
            elif kind == "change":
                g.change_bank_details(
                    op[1], ACCT_EVIL, at=clock[0], channel=op[2], changed_by="ap_clerk"
                )
            elif kind == "callback":
                g.verify_callback(op[1], by="treasury_ops", at=clock[0], confirmed=op[2])
            elif kind == "tick":
                clock[0] += op[1] * H
                g.release_due(clock[0])
        except GuardError:
            pass

    sent = [m[0] for m in sent_meta]
    event(f"bank calls: {min(len(sent), 3)}{'+' if len(sent) >= 3 else ''}")
    event(f"evil account paid: {any(r.account == ACCT_EVIL for r in sent)}")
    # 1. one bank call per idempotency key
    keys = [r.idempotency_key for r in sent]
    assert len(keys) == len(set(keys))
    for r, at, acct_at_send, frozen in sent_meta:
        # 2. money only goes to the account on file at that moment
        assert r.account == acct_at_send
        # 3. per-transaction limits hold
        assert r.amount <= pol.txn_limit(r.rail)
        # 4. never to a frozen payee
        assert not frozen
        # 5. the attacker's account only after a confirmed callback by someone else
        if r.account == ACCT_EVIL:
            assert any(
                v.confirmed and v.account == ACCT_EVIL and v.by != "ap_clerk"
                for v in g.ledger.verifications.get(r.payee_id, ())
            )
        # 6. rolling daily limit, counting what was already sent
        prior = sum(
            (
                q.amount
                for q, qat, _, _ in sent_meta
                if q is not r and qat <= at and at - dt.timedelta(days=1) < q.requested_at <= at
            ),
            Decimal(0),
        )
        assert prior + r.amount <= pol.daily_limit
    # 7. no invoice is paid past its amount
    for (payee_id, ref), inv in g.ledger.invoices.items():
        paid = sum(
            (
                r.amount
                for r in sent
                if r.payee_id == payee_id
                and r.invoice_ref
                and normalize_invoice_ref(r.invoice_ref) == ref
            ),
            Decimal(0),
        )
        assert paid <= inv.amount
