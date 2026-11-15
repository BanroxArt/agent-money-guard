import datetime as dt

import pytest
from hypothesis import given
from hypothesis import strategies as st

from moneyguard import FEDERAL_RESERVE, PROFILES, Rail, Recourse, recall_window

D = dt.date


def test_every_rail_has_a_profile() -> None:
    assert set(PROFILES) == set(Rail)
    for p in PROFILES.values():
        assert p.cite and p.summary


@pytest.mark.parametrize("rail", [Rail.WIRE, Rail.FEDNOW, Rail.RTP])
def test_final_rails_have_no_window(rail: Rail) -> None:
    w = recall_window(rail, D(2026, 11, 25))
    assert w.deadline is None
    assert PROFILES[rail].irrevocable
    assert PROFILES[rail].recourse is Recourse.NONE


def test_ach_credit_reversal_skips_thanksgiving() -> None:
    # Settled Wed Nov 25, 2026. Thu 26 is Thanksgiving. Banking days after:
    # Fri 27 (1), Mon 30 (2), Tue Dec 1 (3), Wed 2 (4), Thu 3 (5).
    w = recall_window(Rail.ACH_CREDIT, D(2026, 11, 25))
    assert w.deadline == D(2026, 12, 3)
    assert w.who == "sender"
    assert "not fraud" in w.covers


def test_ach_debit_business_return_is_two_banking_days() -> None:
    # Settled Fri Dec 24, 2027; Christmas is Saturday and the Banks open Friday,
    # so Mon Dec 27 (1), Tue Dec 28 (2).
    w = recall_window(Rail.ACH_DEBIT, D(2027, 12, 24))
    assert w.deadline == D(2027, 12, 28)
    assert w.who == "counterparty"


def test_ach_debit_consumer_return_rolls_past_weekend() -> None:
    # Nov 25, 2026 + 60 days = Sun Jan 24, 2027; next banking day Mon Jan 25.
    w = recall_window(Rail.ACH_DEBIT, D(2026, 11, 25), consumer_counterparty=True)
    assert w.deadline == D(2027, 1, 25)


def test_ach_debit_consumer_day_60_on_a_weekday() -> None:
    # Jan 5, 2026 + 60 = Fri Mar 6; the banking day after it is Mon Mar 9.
    w = recall_window(Rail.ACH_DEBIT, D(2026, 1, 5), consumer_counterparty=True)
    assert w.deadline == D(2026, 3, 9)


def test_book_transfer_window() -> None:
    assert recall_window(Rail.BOOK, D(2026, 3, 6)).deadline == D(2026, 3, 9)


@given(
    st.dates(min_value=D(2001, 1, 1), max_value=D(2190, 1, 1)),
    st.sampled_from([Rail.ACH_CREDIT, Rail.ACH_DEBIT, Rail.BOOK]),
    st.booleans(),
)
def test_windows_end_on_a_banking_day_after_settlement(
    settled: dt.date, rail: Rail, consumer: bool
) -> None:
    w = recall_window(rail, settled, consumer_counterparty=consumer)
    assert w.deadline is not None
    assert w.deadline > settled
    assert FEDERAL_RESERVE.is_business_day(w.deadline)
    if rail is Rail.ACH_CREDIT:
        assert FEDERAL_RESERVE.count(settled, w.deadline) == 5
    if rail is Rail.ACH_DEBIT and consumer:
        assert w.deadline > settled + dt.timedelta(days=60)
        assert FEDERAL_RESERVE.count(settled + dt.timedelta(days=60), w.deadline) == 1
