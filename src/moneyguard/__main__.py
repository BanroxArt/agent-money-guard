"""Command line: ``python -m moneyguard {check,eval,recall}``.

check FILE      run the requests in a JSON case and print each decision
eval            run the adversarial suite and print the score tables
recall RAIL D   print the unwind window for a payment settled on date D
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import casefile
from .rails import Rail, profile, recall_window


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="moneyguard", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="run the requests in a JSON case file")
    c.add_argument("file", type=Path)
    e = sub.add_parser("eval", help="run the adversarial eval suite")
    e.add_argument("--seeds", type=int, default=10)
    e.add_argument("--json", action="store_true")
    e.add_argument("--no-ablation", action="store_true")
    r = sub.add_parser("recall", help="unwind window for one payment")
    r.add_argument("rail", choices=[x.value for x in Rail])
    r.add_argument("settled", type=dt.date.fromisoformat)
    r.add_argument("--consumer", action="store_true", help="counterparty is a consumer account")
    a = ap.parse_args(argv)

    if a.cmd == "check":
        case = json.loads(a.file.read_text(encoding="utf-8"))
        out = [o.to_dict() for o in casefile.run(case)]
        print(json.dumps(out, indent=2))
        return 0
    if a.cmd == "eval":
        from .evals import run_suite

        rep = run_suite(a.seeds, ablation=not a.no_ablation)
        print(json.dumps(rep.to_dict(), indent=2) if a.json else rep.markdown(), end="")
        return 0
    rail = Rail(a.rail)
    w = recall_window(rail, a.settled, consumer_counterparty=a.consumer)
    print(
        json.dumps(
            {
                "rail": rail.value,
                "settled": w.settled.isoformat(),
                "deadline": w.deadline.isoformat() if w.deadline else None,
                "who": w.who,
                "covers": w.covers,
                "irrevocable": profile(rail).irrevocable,
                "cite": profile(rail).cite,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
