"""The README example runs and its comments are true."""

import re
from pathlib import Path

from moneyguard import Status

README = Path(__file__).resolve().parents[1] / "README.md"


def test_readme_example() -> None:
    block = re.search(r"```python\n(.*?)```", README.read_text(encoding="utf-8"), re.S)
    assert block is not None
    ns: dict[str, object] = {}
    exec(compile(block.group(1), "README.md", "exec"), ns)
    out, held, guard = ns["out"], ns["held"], ns["guard"]
    assert out.status is Status.EXECUTED  # type: ignore[attr-defined]
    assert held.status is Status.HELD  # type: ignore[attr-defined]
    assert held.decision.callback_required  # type: ignore[attr-defined]
    assert held.decision.approvals_required == 1  # type: ignore[attr-defined]
    pid = held.payment.payment_id  # type: ignore[attr-defined]
    assert guard.get(pid).status is Status.REJECTED  # type: ignore[attr-defined]
    assert guard.ledger.frozen("V001")  # type: ignore[attr-defined]
