import pytest

from software_factory.config.schema import AutonomyConfig, PermissionsConfig, RequirementsConfig
from software_factory.exceptions import PermissionDenied
from software_factory.security.approval import (
    human_decision,
    interpret_approval_response,
    record_human_decision,
)
from software_factory.security.permissions import PermissionManager


def manager(level="supervised", **permissions):
    return PermissionManager(
        AutonomyConfig(
            level=level,
            permissions=PermissionsConfig(**permissions),
            requirements=RequirementsConfig(),
        )
    )


def test_supervised_blocks_merge_when_permission_is_disabled():
    decision = manager().evaluate_merge(tests_passed=True, review_decision="APPROVED", human_approved=True)
    assert decision.allowed is False
    assert decision.needs_human is False
    assert "disabled" in decision.reason


def test_supervised_requires_human_approval_before_merge():
    decision = manager(merge_to_main=True).evaluate_merge(
        tests_passed=True,
        review_decision="APPROVED",
        human_approved=None,
    )
    assert decision.allowed is False
    assert decision.needs_human is True


def test_supervised_can_merge_after_explicit_approval_and_requirements():
    decision = manager(merge_to_main=True).evaluate_merge(
        tests_passed=True,
        review_decision="APPROVED",
        human_approved=True,
    )
    assert decision.allowed is True


def test_failed_tests_block_merge_without_asking_for_approval():
    decision = manager(merge_to_main=True).evaluate_merge(
        tests_passed=False,
        review_decision="APPROVED",
        human_approved=True,
    )
    assert decision.allowed is False
    assert decision.needs_human is False


def test_semi_autonomous_merges_only_when_permission_and_requirements_allow():
    allowed = PermissionManager(
        AutonomyConfig(
            level="semi-autonomous",
            permissions=PermissionsConfig(merge_to_main=True),
            requirements=RequirementsConfig(require_human_approval_before_merge=False),
        )
    ).evaluate_merge(tests_passed=True, review_decision="APPROVED", human_approved=None)
    assert allowed.allowed is True

    blocked = PermissionManager(
        AutonomyConfig(
            level="semi-autonomous",
            permissions=PermissionsConfig(merge_to_main=False),
            requirements=RequirementsConfig(require_human_approval_before_merge=False),
        )
    ).evaluate_merge(tests_passed=True, review_decision="APPROVED", human_approved=True)
    assert blocked.allowed is False


def test_fully_autonomous_still_obeys_disabled_permissions_and_requirements():
    denied = manager("fully-autonomous", merge_to_main=False).evaluate_merge(
        tests_passed=True,
        review_decision="APPROVED",
        human_approved=True,
    )
    assert denied.allowed is False

    waiting = PermissionManager(
        AutonomyConfig(
            level="fully-autonomous",
            permissions=PermissionsConfig(merge_to_main=True),
            requirements=RequirementsConfig(require_human_approval_before_merge=True),
        )
    ).evaluate_merge(tests_passed=True, review_decision="APPROVED", human_approved=None)
    assert waiting.needs_human is True

    permitted = PermissionManager(
        AutonomyConfig(
            level="fully-autonomous",
            permissions=PermissionsConfig(merge_to_main=True),
            requirements=RequirementsConfig(
                tests_must_pass=False,
                reviewer_must_approve=False,
                require_human_approval_before_merge=False,
            ),
        )
    ).evaluate_merge(tests_passed=False, review_decision=None, human_approved=None)
    assert permitted.allowed is True


def test_disabled_permission_cannot_be_bypassed():
    gate = manager(read_files=False, modify_files=False, deploy_to_production=False)
    with pytest.raises(PermissionDenied):
        gate.require("read_files")
    deploy = gate.evaluate_deploy(human_approved=True)
    assert deploy.allowed is False


def test_supervised_deploy_still_needs_a_human_when_permission_is_on():
    decision = manager(deploy_to_production=True).evaluate_deploy(human_approved=None)
    assert decision.needs_human is True
    approved = manager(deploy_to_production=True).evaluate_deploy(human_approved=True)
    assert approved.allowed is True


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, "missing"),
        ("", "ambiguous"),
        ("y", "ambiguous"),
        ("yes", "ambiguous"),
        ("approve please", "ambiguous"),
        ("approve", "approved"),
        ("  REJECT  ", "rejected"),
    ],
)
def test_only_exact_approval_words_count(text, expected):
    assert interpret_approval_response(text) == expected


def test_ambiguous_response_is_not_recorded():
    state = {"pending_approval": {"kind": "merge"}, "approvals": []}
    with pytest.raises(PermissionDenied):
        record_human_decision(state, "yes")
    assert state["approvals"] == []
    record_human_decision(state, "approved", "ship it")
    assert human_decision(state, "merge") is True
