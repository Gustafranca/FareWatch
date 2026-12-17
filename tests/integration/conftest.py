"""Integration tests run the validation skills' own checks against the live stack.

A session fixture snapshots row counts (every raw/core/ops table except ops.pipeline_runs)
and the 4 topics' message offsets before the run, and fails the session if anything changed.
"""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "validation"))
import fwcheck  # noqa: E402
import state  # noqa: E402


def pytest_collection_modifyitems(items):
    here = pathlib.Path(__file__).parent
    for item in items:
        if here in pathlib.Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session", autouse=True)
def unchanged_state():
    try:
        before = state.snapshot()
    except Exception as e:  # stack not up: let the tests themselves report it
        print(f"state snapshot unavailable: {fwcheck.mask(e)}")
        yield
        return
    yield
    after = state.snapshot()
    diff = state.diff(before, after)
    print("\nstate before/after:\n" + state.render(before, after))
    assert not diff, f"tests changed database/topic state: {diff}"


def skill(name):
    return fwcheck.load_skill(name)
