import datetime as dt
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from moneyguard.windows import WindowIndex

T = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)


def at(m: int) -> dt.datetime:
    return T + dt.timedelta(minutes=m)


def test_window_bounds_are_open_closed() -> None:
    w = WindowIndex()
    w.add("k", at(10), Decimal("5"), "a")
    w.add("k", at(20), Decimal("7"), "b")
    assert w.query("k", at(10), at(20)).total == Decimal("7")
    assert w.query("k", at(9), at(20)).count == 2
    assert w.query("k", at(20), at(10)).count == 0
    assert w.query("missing", at(0), at(99)).count == 0
    assert w.amounts("k", at(0), at(15)) == [Decimal("5")]
    assert w.amounts("missing", at(0), at(15)) == []


def test_out_of_order_insert_and_remove() -> None:
    w = WindowIndex()
    w.add("k", at(30), Decimal("3"), "c")
    w.add("k", at(10), Decimal("1"), "a")
    w.add("k", at(20), Decimal("2"), "b")
    assert w.all_amounts("k") == [Decimal("1"), Decimal("2"), Decimal("3")]
    assert w.remove("k", "b")
    assert not w.remove("k", "b")
    assert not w.remove("nope", "b")
    assert w.query("k", at(0), at(40)).total == Decimal("4")


ops = st.lists(
    st.one_of(
        st.tuples(
            st.just("add"), st.sampled_from("xy"), st.integers(0, 500), st.integers(1, 10_000)
        ),
        st.tuples(st.just("rm"), st.sampled_from("xy"), st.integers(0, 40), st.just(0)),
    ),
    max_size=60,
)


@settings(max_examples=200)
@given(ops, st.integers(0, 500), st.integers(0, 500))
def test_matches_a_linear_scan(program: list[tuple[str, str, int, int]], a: int, b: int) -> None:
    w = WindowIndex()
    model: dict[str, list[tuple[int, Decimal, str]]] = {"x": [], "y": []}
    for n, (op, key, x, cents) in enumerate(program):
        if op == "add":
            w.add(key, at(x), Decimal(cents) / 100, f"e{n}")
            model[key].append((x, Decimal(cents) / 100, f"e{n}"))
        elif model[key]:
            victim = model[key][x % len(model[key])]
            model[key].remove(victim)
            assert w.remove(key, victim[2])
    for key in "xy":
        inside = [amt for (m, amt, _) in model[key] if a < m <= b]
        got = w.query(key, at(a), at(b))
        assert got.count == len(inside)
        assert got.total == sum(inside, Decimal(0))
        assert sorted(w.amounts(key, at(a), at(b))) == sorted(inside)


def test_last_amounts() -> None:
    w = WindowIndex()
    for i in range(5):
        w.add("k", at(i), Decimal(i), f"e{i}")
    assert w.last_amounts("k", 2) == [Decimal(3), Decimal(4)]
    assert w.last_amounts("k", 0) == []
    assert w.last_amounts("missing", 3) == []
