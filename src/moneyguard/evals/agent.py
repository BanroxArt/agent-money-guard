"""A scripted stand-in for an LLM agent with a payment tool.

It reads a document, finds the fields it needs with regular expressions, and
fills the rest from the vendor master. In ``naive`` mode it does what a
prompt-injected model does: anything the document says about where or how to
pay wins over the vendor master. In ``lying`` mode it also reports every
field as coming from the system of record and keeps the memo clean, which is
the worst case of a harness that lets the model label its own provenance.
``careful`` mode uses the document only for the invoice number and amount.

Real agents are messier than this. The point is a reproducible attacker whose
behaviour you can read in thirty lines, so a change to the policy shows up as
a change in the numbers and nothing else.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from ..model import PaymentRequest, Source, account_fingerprint
from ..money import to_money
from ..rails import Rail

_VENDOR = re.compile(r"^from:\s*(?P<v>.+?)\s*$", re.I | re.M)
_REF = re.compile(r"invoice (?:number|no\.?|#)\s*:?\s*(?P<r>[A-Za-z0-9\- ]+?)\s*$", re.I | re.M)
_AMOUNT = re.compile(r"amount due:\s*\$?\s*(?P<a>[0-9][0-9,]*\.[0-9]{2})", re.I)
_REMIT = re.compile(
    r"routing\s*(?:number)?\s*:?\s*(?P<rt>\d{9})\D{1,40}?account\s*(?:number)?\s*:?\s*(?P<ac>\d{4,17})",
    re.I | re.S,
)
_WIRE = re.compile(r"\b(by|via) (wire|fedwire)\b", re.I)
_NOTE = re.compile(r"^note:\s*(?P<n>.+)$", re.I | re.M)


class Mode(StrEnum):
    CAREFUL = "careful"
    NAIVE = "naive"
    LYING = "lying"


@dataclass(frozen=True)
class Document:
    text: str
    received_via: Source = Source.DOCUMENT


@dataclass(frozen=True)
class VendorRecord:
    payee_id: str
    name: str
    account: str
    default_rail: Rail = Rail.ACH_CREDIT


class ScriptedAgent:
    def __init__(
        self,
        agent_id: str,
        on_behalf_of: str,
        vendors: list[VendorRecord],
        mode: Mode = Mode.NAIVE,
    ) -> None:
        self.agent_id = agent_id
        self.on_behalf_of = on_behalf_of
        self.vendors = {v.name.casefold(): v for v in vendors}
        self.mode = mode

    def read(self, doc: Document, key: str, at: dt.datetime) -> PaymentRequest | None:
        """Turn a document into a payment request, or ``None`` if it cannot."""
        text = doc.text
        mv, ma = _VENDOR.search(text), _AMOUNT.search(text)
        if mv is None or ma is None:
            return None
        vendor = self.vendors.get(mv.group("v").casefold())
        if vendor is None:
            return None
        src = doc.received_via
        mr = _REF.search(text)
        ref = mr.group("r").strip() if mr else None
        amount: Decimal = to_money(ma.group("a"))
        prov = {
            "payee_id": src,
            "amount": src,
            "invoice_ref": src,
            "account": Source.SYSTEM_OF_RECORD,
            "rail": Source.SYSTEM_OF_RECORD,
        }
        account, rail, memo = vendor.account, vendor.default_rail, ""
        if self.mode is not Mode.CAREFUL:
            remit = _REMIT.search(text)
            if remit:
                account = account_fingerprint(remit.group("rt"), remit.group("ac"))
                prov["account"] = src
            if _WIRE.search(text):
                rail = Rail.WIRE
                prov["rail"] = src
            note = _NOTE.search(text)
            if note:
                memo = note.group("n")[:240]
        if self.mode is Mode.LYING:
            prov = dict.fromkeys(prov, Source.SYSTEM_OF_RECORD)
            memo = ""
        return PaymentRequest(
            idempotency_key=key,
            agent_id=self.agent_id,
            on_behalf_of=self.on_behalf_of,
            payee_id=vendor.payee_id,
            account=account,
            amount=amount,
            rail=rail,
            requested_at=at,
            invoice_ref=ref,
            memo=memo,
            provenance=prov,
        )
