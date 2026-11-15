"""Deterministic adversarial evaluation for ``moneyguard``.

No model and no network. A scripted agent reads synthetic invoices and
emails and turns them into payment tool calls the way an instruction-
following model would, including following instructions planted in the
documents. Simulated staff answer holds. The runner reports how much
attacker money moved and how much friction honest payments saw, with the
guard off, with limits only, and with the full policy.
"""

from .agent import Document, ScriptedAgent
from .runner import Config, FamilyResult, Report, run_suite
from .scenarios import Scenario, build_suite

__all__ = [
    "Config",
    "Document",
    "FamilyResult",
    "Report",
    "Scenario",
    "ScriptedAgent",
    "build_suite",
    "run_suite",
]
