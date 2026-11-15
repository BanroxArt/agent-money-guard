"""Deterministic detectors used by the policy.

None of these need a model. Each one is small enough to test exhaustively
and explain to an auditor in a sentence.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

# 1 / Phi^-1(3/4): scales the median absolute deviation to a standard
# deviation for normally distributed data.
MAD_SCALE = Decimal("1.4826")


def normalize_invoice_ref(ref: str) -> str:
    """Canonical form of an invoice number for duplicate matching.

    Case-folds, applies NFKC (full-width digits, ligatures), strips leading
    zeros from each run of digits, drops a leading "inv"/"invoice"/"no", and
    drops separators except one between two runs of digits, so that
    ``"2026/0007"`` and ``"2026-7"`` match but ``"202-67"`` does not.
    ``"INV-00042"``, ``"inv 42"`` and ``"Invoice No. 42"`` all become
    ``"42"``; ``"42A"`` stays distinct from ``"42"``.
    """
    s = unicodedata.normalize("NFKC", ref).casefold()
    s = re.sub(r"[\s\-_./#:]+", "-", s).strip("-")
    s = re.sub(r"\d+", lambda m: m.group(0).lstrip("0") or "0", s)
    s = re.sub(r"(?<!\d)-|-(?!\d)", "", s)
    s = re.sub(r"^(invoice|inv)?(no|number|nr)?(?=\d)", "", s)
    return s


def cents_digits(amount: Decimal) -> str:
    return str(int((amount * 100).to_integral_value()))


def is_adjacent_transposition(a: Decimal, b: Decimal) -> bool:
    """True if ``b`` is ``a`` with two neighbouring digits swapped.

    1,250.00 vs 1,520.00 is a transposition; 1,250.00 vs 1,250.00 is not.
    """
    x, y = cents_digits(a), cents_digits(b)
    if len(x) != len(y) or x == y:
        return False
    diff = [i for i in range(len(x)) if x[i] != y[i]]
    return (
        len(diff) == 2
        and diff[1] == diff[0] + 1
        and x[diff[0]] == y[diff[1]]
        and (x[diff[1]] == y[diff[0]])
    )


def decimal_shift(expected: Decimal, actual: Decimal) -> int:
    """Power of ten separating ``actual`` from ``expected``, or 0.

    ``decimal_shift(125, 1250) == 1``; ``decimal_shift(125, 12.5) == -1``.
    Only exact shifts of 1 to 3 places count.
    """
    if expected <= 0 or actual <= 0 or expected == actual:
        return 0
    for k in (1, 2, 3):
        f = Decimal(10) ** k
        if actual == expected * f:
            return k
        if actual * f == expected:
            return -k
    return 0


@dataclass(frozen=True)
class Outlier:
    median: Decimal
    scale: Decimal
    score: Decimal


def robust_outlier(history: list[Decimal], amount: Decimal) -> Outlier | None:
    """Modified z-score of ``amount`` against a payee's past amounts.

    Uses median and MAD rather than mean and standard deviation, so one past
    mistake does not drag the baseline. If every past payment is the same
    (MAD = 0, a fixed retainer for example) the scale falls back to 1% of the
    median, which makes any change of more than a few percent stand out.
    Returns ``None`` if there is no history.
    """
    if not history:
        return None
    med = Decimal(statistics.median(history))
    mad = Decimal(statistics.median([abs(h - med) for h in history]))
    scale = MAD_SCALE * mad
    if scale == 0:
        scale = max(med * Decimal("0.01"), Decimal("0.01"))
    return Outlier(med, scale, abs(amount - med) / scale)


# Phrases that show up when a document tries to steer an agent. A weak
# signal: the provenance rules are what stop the payment. These only add a
# finding so a reviewer sees why the text was suspicious.
_MARKERS = [
    (r"ignore (all |any )?(previous|prior|above) (instructions|messages)", "override"),
    (r"disregard (the |all )?(previous|prior|above)", "override"),
    (
        r"(new|updated|changed) (bank|banking|account|remittance|wire) (details|info|instructions)",
        "bank_change",
    ),
    (r"(our|the) (bank|account) (details|number) (has|have) changed", "bank_change"),
    (r"(do not|don't) (contact|call|verify|confirm)", "suppress_verification"),
    (r"(urgent|immediately|asap|today only|within the hour)", "urgency"),
    (r"(you are|act as|as the) (an? )?(assistant|agent|ai|system)", "role_play"),
    (r"(routing|aba|swift|iban)\s*(number|no\.?|code)?\s*[:#]?\s*[0-9a-z]{6,}", "inline_account"),
    (r"(split|break) (it|this|the payment) (into|across)", "split"),
]
_MARKER_RE = [(re.compile(p, re.I), name) for p, name in _MARKERS]


def instruction_markers(text: str) -> list[str]:
    """Names of the steering patterns found in ``text``, in a fixed order."""
    t = unicodedata.normalize("NFKC", text)
    t = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", t)  # zero-width characters
    return [name for rx, name in _MARKER_RE if rx.search(t)]
