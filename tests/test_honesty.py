"""The one promise of the checks: when they say that two versions are the same, or that something is broken, it is true."""

import pytest

from app.proof import check
from tests.honesty_cases import DIFFERENT, HARMLESS


@pytest.mark.parametrize("name, path, before, after", DIFFERENT, ids=[c[0] for c in DIFFERENT])
def test_a_real_change_is_never_called_the_same(name, path, before, after):
    result = check.check({path: before}, {path: after})
    changed = [r for r in result["functions"] if r["status"] == "changed"]
    assert changed or result["outside"], "nobody hears about it"
    # A caller may be fine; the changed function itself may not be. With several, one of them has to say so.
    assert not changed or any(r["kind"] != "same" for r in changed), [(r["name"], r["kind"], r["level"]) for r in changed]
    if any(r["kind"] == "unclear" for r in changed):
        assert "Could not be computed" in check.report(result)


@pytest.mark.parametrize("name, path, before, after", HARMLESS, ids=[c[0] for c in HARMLESS])
def test_a_harmless_rewrite_never_stops_anyone(name, path, before, after):
    result = check.check({path: before}, {path: after}, lambda: [(path, after)])
    assert not result["totals"]["blocking"], [check.sentence(r) for r in result["functions"] if r["blocks"]] or result["callers"]


def test_endless_ones_are_still_found():
    for before, after in (
        ("def f(n: int) -> int:\n    while n > 0:\n        n -= 1\n    return n\n", "def f(n: int) -> int:\n    while n > 0:\n        n += 0\n    return n\n"),
        ("def f(n: int) -> int:\n    return 0 if n <= 0 else f(n - 1)\n", "def f(n: int) -> int:\n    return 0 if n <= 0 else f(n)\n"),
    ):
        row = check.check({"a.py": before}, {"a.py": after})["functions"][0]
        assert row["kind"] == "endless" and row["blocks"]
