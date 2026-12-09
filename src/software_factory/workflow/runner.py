"""Run, resume, and persist a factory workflow."""

from __future__ import annotations

from pathlib import Path

import typer

from software_factory.config.schema import Settings
from software_factory.exceptions import SoftwareFactoryError
from software_factory.logging_utils import TaskLogger, redact
from software_factory.providers.factory import ProviderFactory
from software_factory.repository.manager import RepositoryManager
from software_factory.security.approval import record_human_decision
from software_factory.security.permissions import PermissionManager
from software_factory.util import new_task_id, utcnow, validate_task_id
from software_factory.workflow.graph import build_graph
from software_factory.workflow.persistence import StateStore
from software_factory.workflow.runtime import Runtime
from software_factory.workflow.state import assignment_view, initial_state

_TERMINAL = {"completed", "incomplete", "rejected"}


class WorkflowRunner:
    def __init__(
        self,
        settings: Settings,
        providers: ProviderFactory | None = None,
        workspace_root: Path | None = None,
    ) -> None:
        self.settings = settings
        if workspace_root is not None:
            self.settings = settings.model_copy(update={"workspace_root": Path(workspace_root).resolve()})
        self.logger = TaskLogger()
        self.permissions = PermissionManager(self.settings.autonomy, self.logger)
        self.providers = providers or ProviderFactory(self.settings)
        self.store = StateStore(self.settings.workspace_root)
        self.runtime = Runtime(self.settings, self.providers, self.permissions, self.logger)
        self.graph = build_graph(self.runtime)

    async def start(self, repo: str, task: str, task_id: str | None = None) -> dict:
        task_id = validate_task_id(task_id) if task_id else new_task_id()
        state = initial_state(task_id, repo, task, self.settings, assignment_view(self.providers))
        return await self._execute(dict(state))

    async def resume(self, task_id: str) -> dict:
        state = self.store.load(task_id)
        if state.get("status") in _TERMINAL and state.get("resume_node") in {"halt", "finalize"}:
            return state
        return await self._execute(state)

    async def decide(self, task_id: str, decision: str, comment: str = "") -> dict:
        state = self.store.load(task_id)
        record_human_decision(state, decision, comment)
        self.store.save(state)
        self._bind(state)
        self.logger.event(
            event="human_decision",
            decision=decision,
            kind=state["approvals"][-1]["kind"],
            comment=comment,
        )
        return await self._execute(state)

    async def _execute(self, state: dict) -> dict:
        snapshot = dict(state)
        self._bind(snapshot)
        try:
            async for chunk in self.graph.astream(
                dict(snapshot),
                stream_mode="updates",
                config={"recursion_limit": 80},
            ):
                if not isinstance(chunk, dict):
                    continue
                for node_name, update in chunk.items():
                    if not isinstance(update, dict):
                        continue
                    snapshot.update(update)
                    snapshot["updated_at"] = utcnow()
                    self._bind(snapshot)
                    if snapshot.get("workspace_path"):
                        self.store.save(snapshot)
                    _print_progress(node_name, snapshot)
        except SoftwareFactoryError as exc:
            snapshot["status"] = "failed"
            snapshot["error"] = redact(str(exc))
            if snapshot.get("workspace_path"):
                self.store.save(snapshot)
            self.logger.event(event="workflow_error", error=str(exc), stage=snapshot.get("stage"))
            raise
        except Exception as exc:
            snapshot["status"] = "failed"
            snapshot["error"] = redact(f"{exc.__class__.__name__}: {exc}")
            if snapshot.get("workspace_path"):
                self.store.save(snapshot)
            self.logger.event(event="workflow_error", error=str(exc), stage=snapshot.get("stage"))
            raise
        self._maybe_remove_checkout(snapshot)
        return snapshot

    def _maybe_remove_checkout(self, snapshot: dict) -> None:
        if snapshot.get("status") != "completed":
            return
        if not self.settings.workflow.workspace.cleanup_on_success:
            return
        task_id = snapshot.get("task_id")
        if not task_id or not snapshot.get("workspace_path"):
            return
        git_config = self.settings.workflow.git
        RepositoryManager(
            self.settings.workspace_root,
            protected_branches=git_config.protected_branches,
            branch_prefix=git_config.branch_prefix,
        ).cleanup_checkout(task_id)
        snapshot["repo_path"] = None
        snapshot["checkout_removed"] = True
        snapshot["updated_at"] = utcnow()
        self.store.save(snapshot)
        self.logger.event(event="workspace_cleanup", task_id=task_id)

    def _bind(self, state: dict) -> None:
        workspace = state.get("workspace_path")
        task_id = state.get("task_id")
        if workspace and task_id:
            self.logger.bind(task_id, Path(workspace))


def exit_code_for(state: dict) -> int:
    status = state.get("status")
    if status == "awaiting_approval":
        return 2
    if status == "completed":
        return 0
    return 1


def _print_progress(node_name: str, state: dict) -> None:
    if node_name == "router":
        return
    stage = state.get("stage") or node_name
    iteration = state.get("iteration", "")
    status = state.get("status", "")
    extra = ""
    review = state.get("review") or {}
    if node_name == "review" and review.get("decision"):
        extra = f" decision={review['decision']}"
    if node_name == "test":
        extra = f" passed={state.get('tests_passed')}"
    typer.echo(f"[{stage}] iteration={iteration} status={status}{extra}")
