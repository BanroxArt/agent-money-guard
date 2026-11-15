import datetime as dt
from decimal import Decimal

import pytest
from support import T0, req, routing

from moneyguard import Rail, Source, Verdict, aba_checksum_ok, account_fingerprint
from moneyguard.model import Finding, Need, PaymentRequest, combine


def test_aba_checksum() -> None:
    assert aba_checksum_ok(routing("123456"))
    assert not aba_checksum_ok("800000000" if aba_checksum_ok("800000001") else "800000001")
    assert not aba_checksum_ok("12345678")
    assert not aba_checksum_ok("12345678x")


def test_check_digit_catches_every_single_digit_error() -> None:
    good = routing("314159")
    for i in range(9):
        for d in "0123456789":
            if d != good[i]:
                assert not aba_checksum_ok(good[:i] + d + good[i + 1 :])


def test_fingerprint_is_stable_and_ignores_formatting() -> None:
    r = routing("000001")
    a = account_fingerprint(r, "0012-3456")
    assert a == account_fingerprint(r[:4] + " " + r[4:], "00123456")
    assert a != account_fingerprint(r, "123456")  # leading zeros matter
    assert a.startswith("acct_") and "123456" not in a


@pytest.mark.parametrize("rt, ac", [("12345", "1"), (routing("000001"), "abc"), ("800000000", "1")])
def test_fingerprint_rejects_bad_input(rt: str, ac: str) -> None:
    if aba_checksum_ok(rt) and any(c.isdigit() for c in ac):
        pytest.skip("valid by construction")
    with pytest.raises(ValueError):
        account_fingerprint(rt, ac)


def test_request_validation() -> None:
    with pytest.raises(ValueError):
        req(amount="0")
    with pytest.raises(ValueError):
        req(amount="-5")
    with pytest.raises(ValueError):
        req(key="")
    with pytest.raises(ValueError):
        req(at=dt.datetime(2026, 3, 2, 15, 0))
    with pytest.raises(TypeError):
        PaymentRequest("k", "a", "b", "V1", "x", 1.5, Rail.WIRE, T0)  # type: ignore[arg-type]


def test_unlabelled_fields_count_as_model_output() -> None:
    r = req(prov={})
    assert r.source_of("account") is Source.MODEL


def test_payload_ignores_time_and_provenance() -> None:
    a = req(at=T0, prov={})
    b = req(at=T0 + dt.timedelta(seconds=5))
    assert a.payload() == b.payload()
    assert req(amount="1000.01").payload() != a.payload()


def test_combine() -> None:
    later = T0 + dt.timedelta(hours=5)
    hold1 = Finding("A", Verdict.HOLD, "", needs=frozenset({Need.APPROVALS}), approvals=1)
    hold2 = Finding("B", Verdict.HOLD, "", needs=frozenset({Need.APPROVALS}), approvals=2)
    hold3 = Finding("C", Verdict.HOLD, "", needs=frozenset({Need.CALLBACK}))
    hold4 = Finding("D", Verdict.HOLD, "", needs=frozenset({Need.TIME}), not_before=later)
    deny = Finding("E", Verdict.DENY, "")
    note = Finding("F", Verdict.ALLOW, "")
    assert combine([note]).verdict is Verdict.ALLOW
    d = combine([hold1, hold2, hold3, hold4, note])
    assert d.verdict is Verdict.HOLD
    assert (d.approvals_required, d.callback_required, d.not_before) == (2, True, later)
    assert combine([hold1, deny]).verdict is Verdict.DENY
    assert d.codes == ("A", "B", "C", "D", "F")
    assert d.to_dict()["verdict"] == "hold"


def test_invoice_amount_is_normalized() -> None:
    from moneyguard import Invoice

    assert Invoice("I", "V", Decimal("5")).amount == Decimal("5.00")
