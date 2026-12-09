"""Autonomy levels and the permission checks the workflow must call.

Prompts are not consulted here. A disabled permission overrides the autonomy
level. Supervised mode adds a human-approval floor for merge and deploy even
when the requirements file turns that flag off.
"""

from __future__ import annotations

from pydantic import BaseModel

from software_factory.config.schema import AutonomyConfig
from software_factory.exceptions import PermissionDenied
from software_factory.logging_utils import TaskLogger


class Decision(BaseModel):
    allowed: bool
    reason: str
    needs_human: bool = False


class PermissionManager:
    def __init__(self, autonomy: AutonomyConfig, logger: TaskLogger | None = None) -> None:
        self.autonomy = autonomy
        self.logger = logger

    @property
    def level(self) -> str:
        return self.autonomy.level

    def check(self, action: str) -> Decision:
        permissions = self.autonomy.permissions
        if not hasattr(permissions, action):
            decision = Decision(allowed=False, reason=f"unknown permission '{action}'")
        else:
            enabled = bool(getattr(permissions, action))
            if enabled:
                decision = Decision(allowed=True, reason=f"{action} is permitted")
            else:
                decision = Decision(
                    allowed=False,
                    reason=f"{action} is disabled and cannot be bypassed",
                )
        self._log(action, decision)
        return decision

    def require(self, action: str) -> None:
        decision = self.check(action)
        if not decision.allowed:
            raise PermissionDenied(decision.reason)

    def evaluate_merge(
        self,
        *,
        tests_passed: bool,
        review_decision: str | None,
        human_approved: bool | None,
    ) -> Decision:
        if not self.autonomy.permissions.merge_to_main:
            return self._logged(
                "merge_to_main",
                Decision(allowed=False, reason="merge_to_main is disabled and cannot be bypassed"),
            )
        requirements = self.autonomy.requirements
        if requirements.tests_must_pass and not tests_passed:
            return self._logged(
                "merge_to_main",
                Decision(allowed=False, reason="tests must pass before merge"),
            )
        if requirements.reviewer_must_approve and review_decision != "APPROVED":
            return self._logged(
                "merge_to_main",
                Decision(allowed=False, reason="reviewer must approve before merge"),
            )
        if self.level == "supervised" and human_approved is not True:
            return self._logged(
                "merge_to_main",
                Decision(
                    allowed=False,
                    reason="supervised mode requires explicit human approval before merge",
                    needs_human=True,
                ),
            )
        if requirements.require_human_approval_before_merge and human_approved is not True:
            return self._logged(
                "merge_to_main",
                Decision(
                    allowed=False,
                    reason="human approval is required before merge",
                    needs_human=True,
                ),
            )
        return self._logged("merge_to_main", Decision(allowed=True, reason=f"{self.level} merge is permitted"))

    def evaluate_deploy(self, *, human_approved: bool | None) -> Decision:
        if not self.autonomy.permissions.deploy_to_production:
            return self._logged(
                "deploy_to_production",
                Decision(
                    allowed=False,
                    reason="deploy_to_production is disabled and cannot be bypassed",
                ),
            )
        if self.level == "supervised" and human_approved is not True:
            return self._logged(
                "deploy_to_production",
                Decision(
                    allowed=False,
                    reason="supervised mode requires explicit human approval before deployment",
                    needs_human=True,
                ),
            )
        if self.autonomy.requirements.require_human_approval_before_deploy and human_approved is not True:
            return self._logged(
                "deploy_to_production",
                Decision(
                    allowed=False,
                    reason="human approval is required before deployment",
                    needs_human=True,
                ),
            )
        return self._logged(
            "deploy_to_production",
            Decision(allowed=True, reason=f"{self.level} deployment is permitted"),
        )

    def _logged(self, action: str, decision: Decision) -> Decision:
        self._log(action, decision)
        return decision

    def _log(self, action: str, decision: Decision) -> None:
        if self.logger is None:
            return
        self.logger.event(
            event="permission_check",
            action=action,
            allowed=decision.allowed,
            needs_human=decision.needs_human,
            reason=decision.reason,
            autonomy=self.level,
        )
