"""Integration tests for validate-dashboard: each skill check is one test (no logic duplicated here)."""
import pytest

from conftest import skill
from fwcheck import assert_check, check_id

pytestmark = pytest.mark.integration

MOD = skill("validate-dashboard")


@pytest.mark.parametrize("fn", MOD.CHECKS, ids=[check_id(f) for f in MOD.CHECKS])
def test_validate_dashboard(fn):
    assert_check(fn, "validate-dashboard")
