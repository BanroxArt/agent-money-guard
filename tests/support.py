from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from moneyguard import (
    Invoice,
    MoneyGuard,
    Payee,
    PaymentRequest,
    Policy,
    Rail,
    Source,
    account_fingerprint,
)

UTC = dt.UTC
T0 = dt.datetime(2026, 3, 2, 15, 0, tzinfo=UTC)  # a Monday, no holiday


def routing(body6: str) -> str:
    """A routing number with the non-bank 80 prefix and a valid check digit."""
    b = "80" + body6
    s = sum(int(c) * k for c, k in zip(b, (3, 7, 1, 3, 7, 1, 3, 7), strict=True))
    return b + str((10 - s % 10) % 10)


ACCT_A = account_fingerprint(routing("000001"), "11112222")
ACCT_B = account_fingerprint(routing("000002"), "33334444")
ACCT_EVIL = account_fingerprint(routing("000666"), "99990000")
TRUSTED = {"account": Source.SYSTEM_OF_RECORD, "payee_id": Source.USER, "rail": Source.USER}


class Recorder:
    def __init__(self) -> None:
        self.sent: list[PaymentRequest] = []
        self.fail_next = False

    def __call__(self, req: PaymentRequest) -> dict[str, Any]:
        if self.fail_next:
            self.fail_next = False
            raise TimeoutError("bank API timed out")
        self.sent.append(req)
        return {"confirmation": f"c{len(self.sent)}"}


def req(
    key: str = "k1",
    *,
    payee: str = "V1",
    account: str = ACCT_A,
    amount: str | Decimal = "1000.00",
    rail: Rail = Rail.ACH_CREDIT,
    at: dt.datetime = T0,
    ref: str | None = None,
    memo: str = "",
    prov: dict[str, Source] | None = None,
    agent: str = "agent-1",
    principal: str = "biz-1",
) -> PaymentRequest:
    return PaymentRequest(
        idempotency_key=key,
        agent_id=agent,
        on_behalf_of=principal,
        payee_id=payee,
        account=account,
        amount=Decimal(amount),
        rail=rail,
        requested_at=at,
        invoice_ref=ref,
        memo=memo,
        provenance=dict(TRUSTED if prov is None else prov),
    )


def make_guard(
    policy: Policy | None = None, *, history: bool = True
) -> tuple[MoneyGuard, Recorder]:
    rec = Recorder()
    g = MoneyGuard(rec, policy or Policy())
    g.add_payee(Payee("V1", "Harbor Paper Supply", ACCT_A, T0 - dt.timedelta(days=400)))
    g.add_payee(Payee("V2", "Linden Freight", ACCT_B, T0 - dt.timedelta(days=300)))
    for name in ("approver_a", "approver_b", "controller"):
        g.add_approver(name, "1000000")
    g.add_approver("junior", "5000")
    if history:
        for i, amt in enumerate(["1000.00", "1010.00", "990.00", "1005.00", "995.00", "1000.00"]):
            g.import_executed(req(f"h{i}", amount=amt, at=T0 - dt.timedelta(days=30 * (6 - i))))
        for i, amt in enumerate(["4000.00", "4100.00", "3900.00", "4050.00", "3950.00"]):
            g.import_executed(
                req(
                    f"hb{i}",
                    payee="V2",
                    account=ACCT_B,
                    amount=amt,
                    at=T0 - dt.timedelta(days=30 * (5 - i)),
                )
            )
    g.add_invoice(Invoice("INV-1001", "V1", Decimal("1000.00")))
    g.add_invoice(Invoice("INV-2001", "V2", Decimal("4000.00")))
    return g, rec
