"""Workflow state and the fields persisted between stages."""

from __future__ import annotations

from typing import TypedDict

from software_factory.config.schema import ROLES, Settings
from software_factory.util import utcnow


class FactoryState(TypedDict, total=False):
    task_id: str
    repo_source: str
    task: str
    workspace_path: str
    repo_path: str
    branch: str
    base_branch: str
    project_instructions: str
    repository_context: dict
    plan: dict | None
    developer_report: dict | None
    developer_reports: list
    modified_files: list
    test_commands: list
    test_results: list
    test_analysis: dict | None
    tests_passed: bool
    tests_executed: bool
    tests_environmental: bool
    review: dict | None
    reviews: list
    iteration: int
    max_iterations: int
    status: str
    stage: str
    next_action: str
    resume_node: str
    pending_approval: dict | None
    approvals: list
    error: str | None
    final_result: dict | None
    commit_sha: str | None
    push_result: dict | None
    pull_request: dict | None
    merge_result: dict | None
    progress: list
    created_at: str
    updated_at: str
    last_diff: str
    model_assignments: dict


def effective_max_iterations(settings: Settings) -> int:
    return max(1, min(settings.workflow.max_iterations, settings.autonomy.requirements.max_iterations))


def initial_state(task_id: str, repo: str, task: str, settings: Settings, assignments: dict) -> FactoryState:
    now = utcnow()
    return {
        "task_id": task_id,
        "repo_source": repo,
        "task": task,
        "iteration": 1,
        "max_iterations": effective_max_iterations(settings),
        "status": "running",
        "stage": "start",
        "resume_node": "initialize",
        "next_action": "initialize",
        "approvals": [],
        "progress": [],
        "developer_reports": [],
        "reviews": [],
        "modified_files": [],
        "test_results": [],
        "test_commands": [],
        "project_instructions": "",
        "repository_context": {},
        "tests_passed": False,
        "tests_executed": False,
        "tests_environmental": False,
        "created_at": now,
        "updated_at": now,
        "model_assignments": assignments,
        "error": None,
        "pending_approval": None,
    }


def assignment_view(providers) -> dict:
    view = {}
    for role in ROLES:
        provider = providers.for_role(role)
        view[role] = {"provider": provider.provider_name, "model": provider.model}
    return view
