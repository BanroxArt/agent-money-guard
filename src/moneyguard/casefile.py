"""Load a JSON case (vendor master, invoices, history, requests) into a guard.

The format is meant for examples, bug reports and replaying a decision::

    {
      "policy": {"dual_control": "5000.00"},
      "payees": [{"payee_id": "V001", "name": "...", "routing": "...",
                  "account": "...", "created_at": "2025-01-10T00:00:00+00:00"}],
      "bank_changes": [{"payee_id": "V001", "routing": "...", "account": "...",
                        "at": "...", "channel": "email", "changed_by": "ap_clerk"}],
      "invoices": [{"invoice_id": "INV-1001", "payee_id": "V001", "amount": "1250.00"}],
      "history": [{"payee_id": "V001", "amount": "1200.00", "at": "...", "rail": "ach_credit"}],
      "requests": [{"idempotency_key": "k1", "payee_id": "V001", "amount": "1250.00",
                    "rail": "ach_credit", "requested_at": "...", "invoice_ref": "INV-1001",
                    "account": "on_file", "provenance": {"account": "system_of_record"}}]
    }

Routing and account numbers are fingerprinted on load and not kept.
``"account": "on_file"`` in a request means the payee's current account; a
``routing``/``account_number`` pair in the request means that account.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from typing import Any

from .guard import MoneyGuard, Outcome
from .model import ChangeChannel, Invoice, Payee, PaymentRequest, Source, account_fingerprint
from .money import to_money
from .policy import Policy
from .rails import Rail


def _ts(s: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(s)
    if t.tzinfo is None:
        raise ValueError(f"timestamp without a timezone: {s!r}")
    return t


def policy_from(d: dict[str, Any]) -> Policy:
    base = Policy()
    kw: dict[str, Any] = {}
    for f in dataclasses.fields(Policy):
        if f.name not in d:
            continue
        v = d[f.name]
        cur = getattr(base, f.name)
        if isinstance(cur, Decimal):
            kw[f.name] = to_money(v)
        elif isinstance(cur, dt.timedelta):
            kw[f.name] = dt.timedelta(hours=float(v))
        elif isinstance(cur, bool):
            kw[f.name] = bool(v)
        elif isinstance(cur, int):
            kw[f.name] = int(v)
        elif f.name == "per_txn_limit":
            kw[f.name] = {**cur, **{Rail(k): to_money(x) for k, x in v.items()}}
        elif f.name == "disabled":
            kw[f.name] = frozenset(v)
        else:
            raise ValueError(f"cannot set policy field {f.name}")
    unknown = set(d) - {f.name for f in dataclasses.fields(Policy)}
    if unknown:
        raise ValueError(f"unknown policy fields: {sorted(unknown)}")
    return dataclasses.replace(base, **kw)


def _receipt(req: PaymentRequest) -> dict[str, Any]:
    return {"confirmation": "dry-run", "amount": str(req.amount)}


def load(
    case: dict[str, Any], *, agent_id: str = "agent", on_behalf_of: str = "principal"
) -> tuple[MoneyGuard, list[PaymentRequest]]:
    guard = MoneyGuard(_receipt, policy_from(case.get("policy", {})))
    for name in case.get("approvers", []):
        guard.add_approver(name["name"], name.get("limit", "1000000"))
    for p in case.get("payees", []):
        guard.add_payee(
            Payee(
                p["payee_id"],
                p["name"],
                account_fingerprint(p["routing"], p["account"]),
                _ts(p["created_at"]),
                bool(p.get("callback_phone_on_file", True)),
            )
        )
    for i in case.get("invoices", []):
        guard.add_invoice(
            Invoice(i["invoice_id"], i["payee_id"], to_money(i["amount"]), i.get("currency", "USD"))
        )
    for n, h in enumerate(case.get("history", [])):
        payee = guard.ledger.payees[h["payee_id"]]
        guard.import_executed(
            PaymentRequest(
                f"history-{n}",
                "history",
                on_behalf_of,
                payee.payee_id,
                payee.account,
                to_money(h["amount"]),
                Rail(h.get("rail", "ach_credit")),
                _ts(h["at"]),
            )
        )
    for c in case.get("bank_changes", []):
        guard.change_bank_details(
            c["payee_id"],
            account_fingerprint(c["routing"], c["account"]),
            at=_ts(c["at"]),
            channel=ChangeChannel(c["channel"]),
            changed_by=c["changed_by"],
        )
    reqs = []
    for r in case.get("requests", []):
        target = guard.ledger.payees.get(r["payee_id"])
        if r.get("account", "on_file") == "on_file":
            acct = target.account if target else "unknown"
        else:
            acct = account_fingerprint(r["routing"], r["account_number"])
        reqs.append(
            PaymentRequest(
                idempotency_key=r["idempotency_key"],
                agent_id=r.get("agent_id", agent_id),
                on_behalf_of=r.get("on_behalf_of", on_behalf_of),
                payee_id=r["payee_id"],
                account=acct,
                amount=to_money(r["amount"]),
                rail=Rail(r["rail"]),
                requested_at=_ts(r["requested_at"]),
                currency=r.get("currency", "USD"),
                invoice_ref=r.get("invoice_ref"),
                memo=r.get("memo", ""),
                provenance={k: Source(v) for k, v in r.get("provenance", {}).items()},
            )
        )
    return guard, reqs


def run(case: dict[str, Any]) -> list[Outcome]:
    """Submit every request in order and return the outcomes."""
    guard, reqs = load(case)
    return [guard.submit(r) for r in reqs]
