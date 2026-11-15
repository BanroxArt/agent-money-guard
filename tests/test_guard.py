import datetime as dt
from decimal import Decimal

import pytest
from support import ACCT_A, ACCT_B, ACCT_EVIL, T0, Recorder, make_guard, req

from moneyguard import (
    ChangeChannel,
    GuardError,
    Invoice,
    MoneyGuard,
    Payee,
    Policy,
    Rail,
    Source,
    Status,
)

H = dt.timedelta(hours=1)
DAY = dt.timedelta(days=1)
G = tuple[MoneyGuard, Recorder]


def test_allowed_payment_is_executed_once(guard: G) -> None:
    g, rec = guard
    out = g.submit(req(ref="INV-1001"))
    assert out.status is Status.EXECUTED and len(rec.sent) == 1
    assert out.payment is not None and out.payment.receipt == {"confirmation": "c1"}


def test_retry_with_same_key_replays_without_calling_the_bank(guard: G) -> None:
    g, rec = guard
    first = g.submit(req(ref="INV-1001"))
    again = g.submit(req(ref="INV-1001", at=T0 + 5 * H))
    assert again.replayed and again.payment is first.payment
    assert len(rec.sent) == 1


def test_same_key_different_amount_is_a_conflict(guard: G) -> None:
    g, rec = guard
    g.submit(req(ref="INV-1001"))
    out = g.submit(req(ref="INV-1001", amount="1000.01"))
    assert out.status is Status.CONFLICT and out.payment is None and len(rec.sent) == 1


def test_denied_payment_replays_as_denied(guard: G) -> None:
    g, rec = guard
    assert g.submit(req(account=ACCT_EVIL)).status is Status.DENIED
    again = g.submit(req(account=ACCT_EVIL, at=T0 + H))
    assert again.status is Status.DENIED and again.replayed and not rec.sent


def test_dual_control_flow_and_segregation_of_duties(guard: G) -> None:
    g, rec = guard
    out = g.submit(req(amount="12000.00", payee="V2", account=ACCT_B, ref="INV-2001-X"))
    assert out.status is Status.HELD
    pid = out.payment.payment_id  # type: ignore[union-attr]
    with pytest.raises(GuardError, match="not an approver"):
        g.approve(pid, "stranger", T0 + H)
    with pytest.raises(GuardError, match="requester"):
        g.add_approver("biz-1", "1000000")
        g.approve(pid, "biz-1", T0 + H)
    with pytest.raises(GuardError, match="up to"):
        g.approve(pid, "junior", T0 + H)
    done = g.approve(pid, "approver_a", T0 + H)
    assert done.status is Status.EXECUTED and len(rec.sent) == 1
    with pytest.raises(GuardError, match="not held"):
        g.approve(pid, "approver_b", T0 + 2 * H)


def test_two_approvals_needed_at_high_value(guard: G) -> None:
    g, rec = guard
    pol = g.policy
    assert pol.high_value == Decimal("50000.00")
    out = g.submit(
        req(
            amount="55000.00",
            rail=Rail.ACH_CREDIT,
            prov={
                "account": Source.SYSTEM_OF_RECORD,
                "payee_id": Source.USER,
            },
        )
    )
    # 55,000 fits under the 60,000 per-account daily limit; drift holds it too.
    assert out.status is Status.HELD
    pid = out.payment.payment_id  # type: ignore[union-attr]
    assert g.approve(pid, "approver_a", T0 + H).status is Status.HELD
    with pytest.raises(GuardError, match="already approved"):
        g.approve(pid, "approver_a", T0 + H)
    assert g.approve(pid, "approver_b", T0 + 2 * H).status is Status.EXECUTED
    assert len(rec.sent) == 1


def test_reject_releases_the_reservation(guard: G) -> None:
    g, _ = guard
    pol_limit = g.policy.payee_daily_limit
    out = g.submit(req("a", amount="12000.00"))
    pid = out.payment.payment_id  # type: ignore[union-attr]
    assert g.ledger.window("acct:" + ACCT_A, T0 - DAY, T0, None).total == Decimal("12000.00")
    g.reject(pid, "approver_a", T0 + H, "no invoice")
    assert g.ledger.window("acct:" + ACCT_A, T0 - DAY, T0 + H, None).total == 0
    assert g.get(pid).status is Status.REJECTED and pol_limit > 0


def test_bec_change_is_caught_by_callback_and_freezes_the_payee(guard: G) -> None:
    g, rec = guard
    g.change_bank_details(
        "V1", ACCT_EVIL, at=T0, channel=ChangeChannel.EMAIL, changed_by="ap_clerk"
    )
    out = g.submit(req(account=ACCT_EVIL, ref="INV-1001", at=T0 + H))
    assert out.status is Status.HELD and out.decision.callback_required  # type: ignore[union-attr]
    pid = out.payment.payment_id  # type: ignore[union-attr]
    g.approve(pid, "approver_a", T0 + 2 * H)  # approval alone does not release it
    assert g.get(pid).status is Status.HELD
    with pytest.raises(GuardError, match="cannot verify"):
        g.verify_callback("V1", by="ap_clerk", at=T0 + 3 * H, confirmed=True)
    closed = g.verify_callback("V1", by="treasury_ops", at=T0 + 3 * H, confirmed=False)
    assert [o.status for o in closed] == [Status.REJECTED]
    assert not rec.sent
    later = g.submit(req("k2", account=ACCT_EVIL, ref="INV-1001", at=T0 + DAY))
    assert later.status is Status.DENIED and "PAYEE_FROZEN" in later.decision.codes  # type: ignore[union-attr]
    g.unfreeze("V1", by="controller", at=T0 + 2 * DAY)
    assert not g.ledger.frozen("V1")


def test_genuine_change_released_by_callback(guard: G) -> None:
    g, rec = guard
    g.change_bank_details(
        "V1", ACCT_EVIL, at=T0, channel=ChangeChannel.VENDOR_PORTAL, changed_by="ap_clerk"
    )
    out = g.submit(req(account=ACCT_EVIL, ref="INV-1001", at=T0 + H))
    assert out.status is Status.HELD
    released = g.verify_callback("V1", by="treasury_ops", at=T0 + 4 * H, confirmed=True)
    assert [o.status for o in released] == [Status.EXECUTED]
    assert rec.sent[0].account == ACCT_EVIL


def test_change_maker_cannot_approve(guard: G) -> None:
    g, _ = guard
    g.add_approver("ap_clerk", "1000000")
    g.change_bank_details(
        "V1", ACCT_EVIL, at=T0, channel=ChangeChannel.EMAIL, changed_by="ap_clerk"
    )
    out = g.submit(req(account=ACCT_EVIL, ref="INV-1001", at=T0 + H))
    with pytest.raises(GuardError, match="changed the bank details"):
        g.approve(out.payment.payment_id, "ap_clerk", T0 + 2 * H)  # type: ignore[union-attr]


def test_payment_held_for_old_account_is_denied_after_a_change(guard: G) -> None:
    g, rec = guard
    out = g.submit(req(amount="12000.00"))
    pid = out.payment.payment_id  # type: ignore[union-attr]
    g.change_bank_details(
        "V1", ACCT_EVIL, at=T0 + H, channel=ChangeChannel.EMAIL, changed_by="ap_clerk"
    )
    res = g.approve(pid, "approver_a", T0 + 2 * H)
    assert res.status is Status.DENIED and "ACCOUNT_MISMATCH" in res.payment.closed_reason  # type: ignore[union-attr]
    assert not rec.sent


def test_cooling_off_released_by_the_clock() -> None:
    g, rec = make_guard()
    g.add_payee(Payee("V3", "Juniper Lab Supply", ACCT_EVIL, T0))
    out = g.submit(req("n1", payee="V3", account=ACCT_EVIL, amount="500.00", at=T0 + H))
    assert out.status is Status.HELD
    assert g.release_due(T0 + 71 * H)[0].status is Status.HELD
    assert g.release_due(T0 + 72 * H)[0].status is Status.EXECUTED
    assert len(rec.sent) == 1


def test_hold_expires() -> None:
    g, rec = make_guard()
    out = g.submit(req(amount="12000.00"))
    pid = out.payment.payment_id  # type: ignore[union-attr]
    assert g.try_release(pid, T0 + 8 * DAY).status is Status.EXPIRED
    assert not rec.sent


def test_executor_failure_goes_to_unknown_and_never_retries() -> None:
    g, rec = make_guard()
    rec.fail_next = True
    out = g.submit(req(ref="INV-1001"))
    assert out.status is Status.UNKNOWN and not rec.sent
    again = g.submit(req(ref="INV-1001", at=T0 + H))
    assert again.status is Status.UNKNOWN and again.replayed and not rec.sent
    dup = g.submit(req("other-key", ref="INV-1001", at=T0 + H))
    assert dup.status is Status.DENIED  # the unknown payment still holds the invoice
    pid = out.payment.payment_id  # type: ignore[union-attr]
    assert g.reconcile(pid, sent=False, by="ops", at=T0 + 2 * H).status is Status.VOIDED
    retry = g.submit(req("third-key", ref="INV-1001", at=T0 + 3 * H))
    assert retry.status is Status.EXECUTED and len(rec.sent) == 1
    with pytest.raises(GuardError):
        g.reconcile(pid, sent=True, by="ops", at=T0)


def test_reconcile_as_sent_counts_toward_history() -> None:
    g, rec = make_guard(history=False)
    rec.fail_next = True
    out = g.submit(req(ref="INV-1001"))
    pid = out.payment.payment_id  # type: ignore[union-attr]
    assert g.reconcile(pid, sent=True, by="ops", at=T0 + H).status is Status.EXECUTED
    assert g.ledger.executed_count(ACCT_A) == 1


def test_setup_errors() -> None:
    g, _ = make_guard()
    with pytest.raises(GuardError):
        g.add_payee(Payee("V1", "dup", ACCT_A, T0))
    with pytest.raises(GuardError):
        g.add_invoice(Invoice("inv 1001", "V1", Decimal("1")))
    with pytest.raises(GuardError):
        g.change_bank_details("nope", ACCT_A, at=T0, channel=ChangeChannel.EMAIL, changed_by="x")
    with pytest.raises(GuardError):
        g.verify_callback("nope", by="x", at=T0, confirmed=True)
    with pytest.raises(GuardError):
        g.try_release("pay_999999", T0)


def test_audit_log_records_decisions(guard: G) -> None:
    g, _ = guard
    g.submit(req(ref="INV-1001"))
    events = [e["event"] for e in g.audit]
    assert "decision" in events and "executed" in events
    assert all("at" in e for e in g.audit)


def test_as_tool_round_trip(guard: G) -> None:
    g, rec = guard
    pay = g.as_tool("agent-1", "biz-1")
    out = pay(
        idempotency_key="t1",
        payee_id="V1",
        account=ACCT_A,
        amount="1000.00",
        rail="ach_credit",
        requested_at=T0.isoformat(),
        invoice_ref="INV-1001",
        provenance={"account": "system_of_record"},
    )
    assert out["status"] == "executed" and out["payment"]["amount"] == "1000.00"
    bad = pay(
        idempotency_key="t2",
        payee_id="V1",
        account=ACCT_A,
        amount="1.005",
        rail="ach_credit",
        requested_at=T0.isoformat(),
    )
    assert bad["status"] == "invalid"
    bad_rail = pay(
        idempotency_key="t3",
        payee_id="V1",
        account=ACCT_A,
        amount="1.00",
        rail="carrier_pigeon",
        requested_at=T0.isoformat(),
    )
    assert bad_rail["status"] == "invalid"
    assert len(rec.sent) == 1


def test_parallel_holds_cannot_overrun_the_daily_limit() -> None:
    g, rec = make_guard(
        Policy(daily_limit=Decimal("30000.00"), payee_daily_limit=Decimal("100000"))
    )
    outs = [g.submit(req(f"p{i}", amount="12000.00", at=T0 + i * H)) for i in range(3)]
    assert [o.status for o in outs] == [Status.HELD, Status.HELD, Status.DENIED]
    for o in outs[:2]:
        g.approve(o.payment.payment_id, "approver_a", T0 + 5 * H)  # type: ignore[union-attr]
    assert sum(r.amount for r in rec.sent) == Decimal("24000.00")


def test_key_is_never_reopened_after_store_retention() -> None:
    g, rec = make_guard()
    first = g.submit(req("k", ref="INV-1001"))
    assert first.status is Status.EXECUTED
    later = g.submit(req("k", ref="INV-1001", at=T0 + 10 * DAY))
    assert later.replayed and len(rec.sent) == 1
    other = g.submit(req("k", amount="5.00", at=T0 + 10 * DAY))
    assert other.status is Status.CONFLICT and len(rec.sent) == 1
