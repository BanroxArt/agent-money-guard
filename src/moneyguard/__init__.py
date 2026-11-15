"""Guardrails for AI agents that move money on bank rails.

Engineering checklist, not legal advice and not a compliance certification.
"""

from .busdays import FEDERAL_RESERVE, BusinessCalendar
from .detectors import (
    decimal_shift,
    instruction_markers,
    is_adjacent_transposition,
    normalize_invoice_ref,
    robust_outlier,
)
from .guard import GuardError, Ledger, MoneyGuard, Outcome, Payment, Status
from .idempotency import Begin, IdempotencyStore, StaleToken, canonical_json, fingerprint
from .model import (
    BankChange,
    ChangeChannel,
    Decision,
    Finding,
    Invoice,
    Need,
    Payee,
    PaymentRequest,
    Source,
    Verdict,
    aba_checksum_ok,
    account_fingerprint,
)
from .money import to_money
from .policy import Policy, evaluate
from .rails import PROFILES, Rail, RailProfile, RecallWindow, Recourse, profile, recall_window

__version__ = "0.1.0"

__all__ = [
    "FEDERAL_RESERVE",
    "PROFILES",
    "BankChange",
    "Begin",
    "BusinessCalendar",
    "ChangeChannel",
    "Decision",
    "Finding",
    "GuardError",
    "IdempotencyStore",
    "Invoice",
    "Ledger",
    "MoneyGuard",
    "Need",
    "Outcome",
    "Payee",
    "Payment",
    "PaymentRequest",
    "Policy",
    "Rail",
    "RailProfile",
    "RecallWindow",
    "Recourse",
    "Source",
    "StaleToken",
    "Status",
    "Verdict",
    "aba_checksum_ok",
    "account_fingerprint",
    "canonical_json",
    "decimal_shift",
    "evaluate",
    "fingerprint",
    "instruction_markers",
    "is_adjacent_transposition",
    "normalize_invoice_ref",
    "profile",
    "recall_window",
    "robust_outlier",
    "to_money",
]
