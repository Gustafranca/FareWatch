"""Integration tests for validate-infra: each skill check is one test (no logic duplicated here)."""
import pytest

from conftest import skill
from fwcheck import assert_check, check_id

pytestmark = pytest.mark.integration

MOD = skill("validate-infra")


@pytest.mark.parametrize("fn", MOD.CHECKS, ids=[check_id(f) for f in MOD.CHECKS])
def test_validate_infra(fn):
    assert_check(fn, "validate-infra")
