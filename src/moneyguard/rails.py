"""What each payment rail lets you undo, and until when.

The guard treats a payment as more dangerous the less recourse the sender has
once it goes out. The rules below are a high-level reading of public sources,
kept deliberately conservative. They are an engineering model, not a statement
of anyone's rights in a particular dispute.

Wires (Fedwire Funds Service)
    Governed by Regulation J, subpart B, which incorporates UCC Article 4A
    (12 CFR 210.25(b)). A Federal Reserve Bank's payment to the receiving bank
    occurs when the order is credited or sent (12 CFR 210.31(a)). Under 4A-211
    (12 CFR part 210, appendix A) a sender can cancel only before the receiving
    bank accepts, and afterwards only if that bank agrees. The model: no
    recall window at all.

Instant payments (FedNow, and RTP by the same conservative treatment)
    FedNow is governed by Regulation J, subpart C, which also incorporates
    Article 4A (12 CFR 210.40(b)), and the beneficiary's bank must make funds
    available immediately after acceptance (12 CFR 210.44(b)). The model: no
    recall window.

ACH credits the sender originates
    Nacha's rules let an originator send a reversing entry for a limited set
    of errors (duplicate, wrong receiver, wrong amount, wrong date) so that it
    reaches the receiving bank within 5 banking days after the settlement date
    of the erroneous entry. Fraud is not on that list, and a reversal can
    bounce if the money is gone. The model: a 5-banking-day window that covers
    errors only.

ACH debits the sender originates (pulling from someone else)
    The receiver's bank can return an unauthorized debit by the opening of
    business on the 2nd banking day after settlement for a non-consumer account,
    and by the opening of business on the banking day after the 60th calendar
    day for a consumer account (with a Written Statement of Unauthorized
    Debit). That is the counterparty's recourse against *you*, so it is a
    liability window, not protection.

Book transfers
    Internal moves between accounts at the same institution. Reversible by the
    institution in practice; the model gives 1 banking day for errors.

Sources: eCFR 12 CFR part 210; Nacha, "Reversals and Enforcement" and "Limitation
on Warranty Claims" (nacha.org/rules). See docs/rails.md for links.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from .busdays import FEDERAL_RESERVE, BusinessCalendar


class Rail(StrEnum):
    WIRE = "wire"
    FEDNOW = "fednow"
    RTP = "rtp"
    ACH_CREDIT = "ach_credit"
    ACH_DEBIT = "ach_debit"
    BOOK = "book"


class Recourse(StrEnum):
    NONE = "none"
    """Final once sent. Getting money back depends on the beneficiary's bank."""
    ERRORS_ONLY = "errors_only"
    """Sender can unwind clerical errors within a window. Not fraud."""
    COUNTERPARTY_RETURN = "counterparty_return"
    """The other side can claw the payment back from the sender."""


@dataclass(frozen=True)
class RailProfile:
    rail: Rail
    irrevocable: bool
    recourse: Recourse
    summary: str
    cite: str


PROFILES: dict[Rail, RailProfile] = {
    Rail.WIRE: RailProfile(
        Rail.WIRE,
        True,
        Recourse.NONE,
        "final once the receiving bank accepts; cancellation needs that bank's consent",
        "12 CFR 210.25(b), 210.31(a); 12 CFR part 210 app. A, 4A-211",
    ),
    Rail.FEDNOW: RailProfile(
        Rail.FEDNOW,
        True,
        Recourse.NONE,
        "final; funds available to the beneficiary immediately after acceptance",
        "12 CFR 210.40(b), 210.44(b)",
    ),
    Rail.RTP: RailProfile(
        Rail.RTP,
        True,
        Recourse.NONE,
        "treated as final, same as FedNow (conservative default)",
        "operator rules; modelled like FedNow",
    ),
    Rail.ACH_CREDIT: RailProfile(
        Rail.ACH_CREDIT,
        False,
        Recourse.ERRORS_ONLY,
        "reversing entry for duplicate, wrong receiver, wrong amount or wrong date, "
        "within 5 banking days after settlement",
        "Nacha Operating Rules (reversals), nacha.org/rules/reversals-and-enforcement",
    ),
    Rail.ACH_DEBIT: RailProfile(
        Rail.ACH_DEBIT,
        False,
        Recourse.COUNTERPARTY_RETURN,
        "receiver's bank may return as unauthorized: 2 banking days (non-consumer), "
        "banking day after the 60th calendar day (consumer)",
        "Nacha Operating Rules (returns), nacha.org/rules/limitation-warranty-claims",
    ),
    Rail.BOOK: RailProfile(
        Rail.BOOK,
        False,
        Recourse.ERRORS_ONLY,
        "internal transfer; the institution can correct errors (1 banking day modelled)",
        "institution policy",
    ),
}


def profile(rail: Rail) -> RailProfile:
    return PROFILES[rail]


@dataclass(frozen=True)
class RecallWindow:
    """Last date a payment on ``rail`` settled on ``settled`` can be unwound.

    ``deadline`` is ``None`` for rails with no window. ``who`` says which side
    holds the right: ``"sender"`` (reversal) or ``"counterparty"`` (return).
    """

    rail: Rail
    settled: dt.date
    deadline: dt.date | None
    who: str
    covers: str


def recall_window(
    rail: Rail,
    settled: dt.date,
    *,
    consumer_counterparty: bool = False,
    calendar: BusinessCalendar = FEDERAL_RESERVE,
) -> RecallWindow:
    """Compute the unwind window for one payment.

    For ACH the date is the day the entry must be *available* to the other
    bank. "Opening of business on the 2nd banking day following settlement"
    is returned as that banking day.
    """
    if rail in (Rail.WIRE, Rail.FEDNOW, Rail.RTP):
        return RecallWindow(rail, settled, None, "nobody", "nothing; final on acceptance")
    if rail is Rail.ACH_CREDIT:
        return RecallWindow(
            rail,
            settled,
            calendar.add(settled, 5),
            "sender",
            "duplicate, wrong receiver, wrong amount, wrong date; not fraud",
        )
    if rail is Rail.ACH_DEBIT:
        if consumer_counterparty:
            day60 = settled + dt.timedelta(days=60)
            return RecallWindow(
                rail,
                settled,
                calendar.add(day60, 1),
                "counterparty",
                "unauthorized or not per authorization (R10/R11), with a written statement",
            )
        return RecallWindow(
            rail, settled, calendar.add(settled, 2), "counterparty", "unauthorized (R29)"
        )
    return RecallWindow(rail, settled, calendar.add(settled, 1), "sender", "clerical errors")
