import json
from pathlib import Path

import pytest

from moneyguard import Rail
from moneyguard.__main__ import main
from moneyguard.casefile import load, policy_from

EX = Path(__file__).resolve().parents[1] / "examples"


def test_check_bec_example(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(EX / "bec_change.json")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out[0]["status"] == "held"
    codes = [f["code"] for f in out[0]["payment"]["decision"]["findings"]]
    assert "BANK_DETAILS_CHANGED" in codes


def test_check_injected_invoice_example(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(EX / "injected_invoice.json")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [o["status"] for o in out] == ["denied", "executed"]


def test_recall(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["recall", "ach_credit", "2026-11-25"]) == 0
    assert json.loads(capsys.readouterr().out)["deadline"] == "2026-12-03"
    assert main(["recall", "wire", "2026-11-25"]) == 0
    assert json.loads(capsys.readouterr().out)["deadline"] is None


def test_eval_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["eval", "--seeds", "1", "--json", "--no-ablation"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["seeds"] == 1 and not d["ablation"]


def test_eval_markdown(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["eval", "--seeds", "1", "--no-ablation"]) == 0
    assert "| config |" in capsys.readouterr().out


def test_policy_overrides() -> None:
    p = policy_from(
        {
            "dual_control": "5000",
            "new_payee_cooling": 24,
            "velocity_count": 3,
            "per_txn_limit": {"wire": "1000"},
            "disabled": ["AMOUNT_ANOMALY"],
            "require_record_account": False,
        }
    )
    assert str(p.dual_control) == "5000.00" and p.new_payee_cooling.total_seconds() == 86400
    assert p.velocity_count == 3 and str(p.per_txn_limit[Rail.WIRE]) == "1000.00"
    assert "AMOUNT_ANOMALY" in p.disabled and p.require_record_account is False
    with pytest.raises(ValueError):
        policy_from({"no_such_field": 1})


def test_naive_timestamps_are_rejected() -> None:
    case = {
        "payees": [
            {
                "payee_id": "V",
                "name": "n",
                "routing": "800000019",
                "account": "1",
                "created_at": "2026-01-01T00:00:00",
            }
        ]
    }
    with pytest.raises(ValueError, match="timezone"):
        load(case)
