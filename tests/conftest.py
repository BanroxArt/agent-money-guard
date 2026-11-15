from __future__ import annotations

import pytest
from support import Recorder, make_guard

from moneyguard import MoneyGuard


@pytest.fixture
def guard() -> tuple[MoneyGuard, Recorder]:
    return make_guard()
