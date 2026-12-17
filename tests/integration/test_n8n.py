"""Integration tests for validate-n8n: each skill check is one test (no logic duplicated here)."""
import pytest

from conftest import skill
from fwcheck import assert_check, check_id

pytestmark = pytest.mark.integration

MOD = skill("validate-n8n")


@pytest.mark.parametrize("fn", MOD.CHECKS, ids=[check_id(f) for f in MOD.CHECKS])
def test_validate_n8n(fn):
    assert_check(fn, "validate-n8n")
