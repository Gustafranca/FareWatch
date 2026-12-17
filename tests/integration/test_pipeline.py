"""Integration tests for validate-pipeline: the stages run in order on the disposable stack.

A blocking failure skips the later stages; the disposable stack is always torn down and the
teardown (including the main-stack before/after comparison) is asserted.
"""
import pytest

from conftest import skill
from fwcheck import assert_check, check_id, run_check

pytestmark = pytest.mark.integration

MOD = skill("validate-pipeline")
STATE = {"blocked": None}


@pytest.fixture(scope="module", autouse=True)
def disposable_stack():
    yield
    results = run_check(MOD.teardown, "validate-pipeline")
    for r in results:
        print(r.line())
    bad = [r for r in results if r.status == "FAIL"]
    assert not bad, "\n".join(r.line() for r in bad)


@pytest.mark.parametrize("fn", MOD.CHECKS, ids=[check_id(f) for f in MOD.CHECKS])
def test_validate_pipeline(fn):
    if STATE["blocked"]:
        pytest.skip(f"previous stage failed: {STATE['blocked']}")
    results = run_check(fn, "validate-pipeline")
    if any(r.status == "FAIL" and r.blocking for r in results):
        STATE["blocked"] = check_id(fn)
    assert_check(lambda: results, "validate-pipeline")
