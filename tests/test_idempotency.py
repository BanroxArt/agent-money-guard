import datetime as dt
import json
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from moneyguard import Begin, IdempotencyStore, StaleToken, canonical_json, fingerprint

T = dt.datetime(2026, 3, 2, 12, 0, tzinfo=dt.UTC)
S = dt.timedelta(seconds=1)


def test_canonical_json_sorts_keys_and_drops_whitespace() -> None:
    assert canonical_json({"b": 1, "a": [True, None, "x"]}) == '{"a":[true,null,"x"],"b":1}'


def test_decimals_hash_by_value_not_scale() -> None:
    assert canonical_json(Decimal("10.0")) == canonical_json(Decimal("10.00")) == '"10"'
    assert canonical_json(Decimal("0.00")) == '"0"'
    assert canonical_json(Decimal("1E+2")) == '"100"'
    assert fingerprint({"a": Decimal("1.50")}) == fingerprint({"a": Decimal("1.5")})


def test_unicode_is_kept_not_escaped() -> None:
    assert canonical_json({"memo": "caf\u00e9"}) == '{"memo":"caf\u00e9"}'


@pytest.mark.parametrize("bad", [1.0, {1: "x"}, object(), Decimal("NaN")])
def test_rejects_ambiguous_values(bad: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        canonical_json(bad)


json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=5), c, max_size=4),
    max_leaves=12,
)


@given(json_values)
def test_canonical_json_is_valid_json_and_order_free(v: object) -> None:
    text = canonical_json(v)
    assert json.loads(text) == v
    if isinstance(v, dict):
        flipped = dict(reversed(list(v.items())))
        assert canonical_json(flipped) == text


def test_new_then_replay() -> None:
    s = IdempotencyStore()
    b = s.begin("k", "fp", T)
    assert b.outcome is Begin.NEW
    s.complete("k", b.token, {"payment_id": "p1"})
    r = s.begin("k", "fp", T + S)
    assert r.outcome is Begin.REPLAY and r.result == {"payment_id": "p1"}


def test_same_key_other_payload_conflicts() -> None:
    s = IdempotencyStore()
    s.begin("k", "fp1", T)
    assert s.begin("k", "fp2", T + S).outcome is Begin.CONFLICT


def test_in_flight_then_lease_takeover_fences_the_old_worker() -> None:
    s = IdempotencyStore(lease=dt.timedelta(seconds=30))
    first = s.begin("k", "fp", T)
    assert s.begin("k", "fp", T + 10 * S).outcome is Begin.IN_FLIGHT
    second = s.begin("k", "fp", T + 31 * S)
    assert second.outcome is Begin.NEW and second.token > first.token
    with pytest.raises(StaleToken):
        s.complete("k", first.token, {"payment_id": "late"})
    s.complete("k", second.token, {"payment_id": "p2"})
    with pytest.raises(StaleToken):
        s.complete("k", second.token, {"payment_id": "again"})


def test_retention_expiry_frees_the_key() -> None:
    s = IdempotencyStore(lease=dt.timedelta(seconds=5), retention=dt.timedelta(hours=1))
    b = s.begin("k", "fp1", T)
    s.complete("k", b.token, {})
    assert s.begin("k", "fp2", T + dt.timedelta(minutes=59)).outcome is Begin.CONFLICT
    assert s.begin("k", "fp2", T + dt.timedelta(hours=1)).outcome is Begin.NEW


def test_abandon_and_sweep() -> None:
    s = IdempotencyStore(lease=dt.timedelta(seconds=5), retention=dt.timedelta(minutes=1))
    b = s.begin("k", "fp", T)
    s.abandon("k", b.token + 99)  # wrong token: ignored
    assert len(s) == 1
    s.abandon("k", b.token)
    assert len(s) == 0
    s.begin("a", "fp", T)
    s.begin("b", "fp", T + dt.timedelta(seconds=50))
    assert s.sweep(T + dt.timedelta(seconds=61)) == 1
    assert len(s) == 1


def test_complete_unknown_key() -> None:
    with pytest.raises(StaleToken):
        IdempotencyStore().complete("nope", 1, {})


def test_bad_configuration() -> None:
    with pytest.raises(ValueError):
        IdempotencyStore(lease=dt.timedelta(0))
    with pytest.raises(ValueError):
        IdempotencyStore(lease=dt.timedelta(hours=2), retention=dt.timedelta(hours=1))


@given(
    st.lists(
        st.tuples(st.sampled_from("abc"), st.sampled_from(["x", "y"]), st.integers(0, 120)),
        max_size=30,
    )
)
def test_at_most_one_completion_per_key_and_payload(ops: list[tuple[str, str, int]]) -> None:
    """Whatever the interleaving, a key never records two results."""
    s = IdempotencyStore(lease=dt.timedelta(seconds=30), retention=dt.timedelta(hours=1))
    done: dict[str, str] = {}
    for key, fp, sec in sorted(ops, key=lambda o: o[2]):
        b = s.begin(key, fp, T + sec * S)
        if b.outcome is Begin.NEW:
            assert key not in done
            s.complete(key, b.token, {"fp": fp})
            done[key] = fp
        elif b.outcome is Begin.REPLAY:
            assert done[key] == fp and b.result == {"fp": fp}
        elif b.outcome is Begin.CONFLICT:
            assert done.get(key, fp) != fp or key not in done
