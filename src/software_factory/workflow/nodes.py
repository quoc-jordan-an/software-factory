"""LangGraph nodes for one factory task.

Nodes return partial state updates. Permission checks, test execution, and git
writes happen here so an agent cannot skip them by wording its prompt differently.
"""

from __future__ import annotations

from pathlib import Path

from software_factory.agents.context import developer_input, planner_input, reviewer_input, tester_context
from software_factory.agents.developer import DeveloperAgent
from software_factory.agents.planner import PlannerAgent
from software_factory.agents.prompts import build_system_prompt, load_prompt
from software_factory.agents.reviewer import ReviewerAgent
from software_factory.agents.schemas import ReviewFinding, TestReport
from software_factory.agents.tester import TesterAgent
from software_factory.exceptions import AgentError, PermissionDenied, ProviderError, WorkspaceError
from software_factory.logging_utils import redact
from software_factory.repository.discover import choose_primary, suggest_test_commands
from software_factory.repository.git import GitWorkspace
from software_factory.repository.inspect import inspect_repository
from software_factory.repository.manager import RepositoryManager
from software_factory.security.approval import human_decision
from software_factory.tools.registry import build_agent_tools
from software_factory.tools.terminal import TerminalTools
from software_factory.util import utcnow
from software_factory.workflow.actions import (
    commit_message,
    create_pull_request,
    diff_packet,
    looks_environmental,
    merge_pull_request,
    push_branch,
)
from software_factory.workflow.present import format_plan
from software_factory.workflow.runtime import Runtime
from software_factory.workflow.state import FactoryState


class WorkflowNodes:
    def __init__(self, runtime: Runtime) -> None:
        self.rt = runtime

    async def router(self, state: FactoryState) -> dict:
        return {"stage": state.get("stage") or "start"}

    async def initialize(self, state: FactoryState) -> dict:
        decision = self.rt.permissions.check("create_branches")
        if not decision.allowed:
            return self._fail(state, "initialize", decision.reason)
        manager = self._manager()
        try:
            prepared = manager.create(state["task_id"], state["repo_source"])
        except WorkspaceError as exc:
            return self._fail(state, "initialize", str(exc))
        self.rt.logger.bind(state["task_id"], prepared.task_dir)
        self.rt.logger.event(
            event="workspace_created",
            stage="initialize",
            branch=prepared.branch,
            base_branch=prepared.base_branch,
            source=prepared.source,
        )
        return self._step(
            state,
            "initialize",
            f"{'Reused checkout' if prepared.reused else 'Created workspace'} on branch {prepared.branch}.",
            next_action="inspect",
            resume_node="inspect",
            workspace_path=str(prepared.task_dir),
            repo_path=str(prepared.repo_path),
            branch=prepared.branch,
            base_branch=prepared.base_branch,
            repo_source=prepared.source,
            status="running",
            error=None,
        )

    async def inspect(self, state: FactoryState) -> dict:
        repo = Path(state["repo_path"])
        try:
            snapshot = inspect_repository(repo)
        except OSError as exc:
            return self._fail(state, "inspect", f"could not inspect the repository: {exc}")
        instructions = snapshot.pop("project_instructions", "")
        self.rt.logger.event(
            event="repository_inspected",
            stage="inspect",
            files=snapshot.get("file_count_listed"),
            markers=snapshot.get("markers"),
        )
        return self._step(
            state,
            "inspect",
            "Inspected the target repository.",
            next_action="plan",
            resume_node="plan",
            repository_context=snapshot,
            project_instructions=instructions,
            status="running",
        )

    async def plan(self, state: FactoryState) -> dict:
        try:
            agent = self._agent(state, "planner", PlannerAgent, "planner_max_turns")
            plan = await agent.create_plan(
                planner_input(state, self.rt.settings.workflow.context_char_limit)
            )
        except (AgentError, ProviderError) as exc:
            return self._fail(state, "plan", redact(str(exc)), resume_node="plan")
        dumped = plan.model_dump()
        self.rt.logger.event(event="plan_created", stage="plan", agent="planner", summary=plan.task_summary)
        return self._step(
            state,
            "plan",
            "Planner produced an implementation plan.",
            next_action="plan_gate",
            resume_node="plan_gate",
            plan=dumped,
            status="running",
            error=None,
        )

    async def plan_gate(self, state: FactoryState) -> dict:
        if state.get("status") == "failed":
            return self._step(state, "plan_gate", "Plan failed.", next_action="halt", resume_node="plan", status="failed")
        if not self.rt.settings.workflow.require_plan_approval:
            return self._step(
                state,
                "plan_gate",
                "Plan approval is not required.",
                next_action="develop",
                resume_node="develop",
                pending_approval=None,
                status="running",
            )
        decision = human_decision(state, "plan")
        if decision is True:
            self.rt.logger.event(event="human_decision", stage="plan_gate", kind="plan", decision="approved")
            return self._step(
                state,
                "plan_gate",
                "Plan approved.",
                next_action="develop",
                resume_node="develop",
                pending_approval=None,
                status="running",
            )
        if decision is False:
            self.rt.logger.event(event="human_decision", stage="plan_gate", kind="plan", decision="rejected")
            return self._step(
                state,
                "plan_gate",
                "Plan rejected.",
                next_action="halt",
                resume_node="halt",
                pending_approval=None,
                status="rejected",
                error="The plan was rejected.",
            )
        prompt = "Approve this implementation plan?\n\n" + format_plan(state.get("plan"))
        return self._wait(state, "plan", prompt, "Waiting for human approval of the plan.")

    async def develop(self, state: FactoryState) -> dict:
        try:
            agent = self._agent(state, "developer", DeveloperAgent, "developer_max_turns")
            report = await agent.implement(
                developer_input(state, self.rt.settings.workflow.context_char_limit)
            )
        except (AgentError, ProviderError) as exc:
            return self._fail(state, "develop", redact(str(exc)), resume_node="develop")
        git = self._git(state)
        files = git.changed_files()
        reports = list(state.get("developer_reports") or [])
        reports.append(report.model_dump())
        self.rt.logger.event(
            event="developer_finished",
            stage="develop",
            agent="developer",
            iteration=state.get("iteration"),
            files=files,
        )
        return self._step(
            state,
            "develop",
            f"Developer finished iteration {state.get('iteration')}.",
            next_action="test",
            resume_node="test",
            developer_report=report.model_dump(),
            developer_reports=reports,
            modified_files=files,
            status="running",
            error=None,
        )

    async def test(self, state: FactoryState) -> dict:
        permission = self.rt.permissions.check("run_tests")
        if not permission.allowed:
            message = permission.reason
            if self.rt.settings.autonomy.requirements.tests_must_pass:
                return self._fail(state, "test", message, resume_node="test")
            return self._step(
                state,
                "test",
                message,
                next_action="review",
                resume_node="review",
                tests_executed=False,
                tests_passed=False,
                tests_environmental=False,
                test_results=[{"command": None, "exit_code": None, "ok": False, "output": message}],
            )
        repo = Path(state["repo_path"])
        commands = suggest_test_commands(repo)
        primary = choose_primary(commands, repo)
        displays = [command.display for command in commands]
        if primary is None:
            result_row = {
                "command": None,
                "exit_code": None,
                "ok": False,
                "output": "No test command could be discovered from the repository.",
            }
            return self._step(
                state,
                "test",
                "No test command discovered.",
                next_action="review",
                resume_node="review",
                test_commands=displays,
                test_results=[result_row],
                tests_executed=False,
                tests_passed=False,
                tests_environmental=False,
                test_analysis=None,
            )
        terminal = TerminalTools(
            repo,
            self.rt.permissions,
            self.rt.logger,
            self.rt.settings.workflow.command_timeout_seconds,
            state.get("approvals") or [],
        )
        try:
            executed = terminal.run_argv(primary.argv, permission="run_tests")
        except PermissionDenied as exc:
            return self._fail(state, "test", str(exc), resume_node="test")
        environmental = looks_environmental(executed)
        result_row = {
            "command": primary.display,
            "exit_code": executed.exit_code,
            "ok": executed.ok,
            "output": executed.output,
            "error": executed.error,
        }
        self.rt.logger.event(
            event="tests_executed",
            stage="test",
            command=primary.display,
            exit_code=executed.exit_code,
            environmental=environmental,
        )
        if environmental:
            return self._fail(
                state,
                "test",
                "Test command failed because the environment is not ready, not because an assertion failed. "
                + (executed.error or executed.output[-500:]),
                resume_node="test",
                tests_executed=True,
                tests_passed=False,
                tests_environmental=True,
                test_commands=displays,
                test_results=[result_row],
            )
        analysis = await self._analyze_tests(state, displays, [result_row], executed.ok)
        passed = bool(executed.ok)
        return self._step(
            state,
            "test",
            f"Tests {'passed' if passed else 'failed'} ({primary.display}, exit {executed.exit_code}).",
            next_action="review",
            resume_node="review",
            test_commands=displays,
            test_results=[result_row],
            test_analysis=analysis,
            tests_executed=True,
            tests_passed=passed,
            tests_environmental=False,
            status="running",
        )

    async def review(self, state: FactoryState) -> dict:
        git = self._git(state)
        diff = diff_packet(git, self.rt.settings.workflow.diff_char_limit)
        try:
            agent = self._agent(state, "reviewer", ReviewerAgent, "reviewer_max_turns")
            outcome = await agent.review(
                reviewer_input(state, diff, self.rt.settings.workflow.context_char_limit)
            )
        except (AgentError, ProviderError) as exc:
            return self._fail(state, "review", redact(str(exc)), resume_node="review")
        if (
            outcome.decision == "APPROVED"
            and self.rt.settings.autonomy.requirements.tests_must_pass
            and not state.get("tests_passed")
        ):
            outcome.decision = "CHANGES_REQUESTED"
            outcome.summary += "\nSystem override: approval was blocked because the tests did not pass."
            outcome.findings.append(
                ReviewFinding(
                    severity="error",
                    message="System override: tests have not passed, so this change cannot be approved.",
                )
            )
        dumped = outcome.model_dump()
        reviews = list(state.get("reviews") or [])
        reviews.append(dumped)
        self.rt.logger.event(
            event="review_decision",
            stage="review",
            agent="reviewer",
            decision=outcome.decision,
            iteration=state.get("iteration"),
        )
        if outcome.decision == "APPROVED":
            return self._step(
                state,
                "review",
                "Reviewer approved the change.",
                next_action="commit",
                resume_node="commit",
                review=dumped,
                reviews=reviews,
                last_diff=diff,
                status="running",
            )
        if outcome.decision == "REJECTED":
            return self._step(
                state,
                "review",
                "Reviewer rejected the change.",
                next_action="halt",
                resume_node="halt",
                review=dumped,
                reviews=reviews,
                last_diff=diff,
                status="rejected",
                error=outcome.summary,
            )
        iteration = int(state.get("iteration") or 1)
        maximum = int(state.get("max_iterations") or 1)
        if iteration >= maximum:
            return self._step(
                state,
                "review",
                f"Stopping after {iteration} iteration(s) with unresolved review feedback.",
                next_action="halt",
                resume_node="halt",
                review=dumped,
                reviews=reviews,
                last_diff=diff,
                status="incomplete",
                error="The iteration limit was reached before the reviewer approved the change.",
            )
        return self._step(
            state,
            "review",
            f"Reviewer requested changes. Starting iteration {iteration + 1}.",
            next_action="develop",
            resume_node="develop",
            review=dumped,
            reviews=reviews,
            last_diff=diff,
            iteration=iteration + 1,
            status="running",
        )

    async def commit(self, state: FactoryState) -> dict:
        requirements = self.rt.settings.autonomy.requirements
        if requirements.tests_must_pass and not state.get("tests_passed"):
            return self._fail(state, "commit", "refusing to commit because tests have not passed")
        if requirements.reviewer_must_approve and (state.get("review") or {}).get("decision") != "APPROVED":
            return self._fail(state, "commit", "refusing to commit without reviewer approval")
        permission = self.rt.permissions.check("commit_changes")
        git = self._git(state)
        if not permission.allowed:
            return self._step(
                state,
                "commit",
                "Commit skipped: " + permission.reason,
                next_action="finalize",
                resume_node="finalize",
                commit_sha=None,
                modified_files=git.changed_files(),
                status="running",
            )
        try:
            sha = git.commit_all(commit_message(state))
        except (PermissionDenied, WorkspaceError) as exc:
            return self._fail(state, "commit", str(exc), resume_node="commit")
        files = git.files_changed_since(state.get("base_branch") or "HEAD")
        self.rt.logger.event(event="commit", stage="commit", sha=sha, files=files)
        push_allowed = self.rt.permissions.check("push_branches").allowed
        next_action = "push" if sha and push_allowed else "finalize"
        message = f"Committed {sha}." if sha else "No changes to commit."
        return self._step(
            state,
            "commit",
            message,
            next_action=next_action,
            resume_node=next_action,
            commit_sha=sha,
            modified_files=files or state.get("modified_files") or [],
            status="running",
            error=None,
        )

    async def push(self, state: FactoryState) -> dict:
        permission = self.rt.permissions.check("push_branches")
        if not permission.allowed:
            return self._step(
                state,
                "push",
                "Push skipped: " + permission.reason,
                next_action=self._after_push(state),
                resume_node=self._after_push(state),
                push_result={"pushed": False, "attempted": False, "reason": permission.reason},
            )
        git = self._git(state)
        try:
            result = push_branch(git, self.rt.settings.workflow.git.remote, state["branch"])
        except PermissionDenied as exc:
            return self._fail(state, "push", str(exc), resume_node="push")
        self.rt.logger.event(event="push", stage="push", result=result)
        if result.get("attempted") and not result.get("pushed"):
            return self._fail(state, "push", result.get("reason") or "git push failed", resume_node="push", push_result=result)
        next_action = self._after_push(state)
        return self._step(
            state,
            "push",
            result.get("reason") or "Pushed the task branch.",
            next_action=next_action,
            resume_node=next_action,
            push_result=result,
            status="running",
        )

    async def pull_request(self, state: FactoryState) -> dict:
        permission = self.rt.permissions.check("create_pull_requests")
        if not permission.allowed:
            return self._step(
                state,
                "pull_request",
                "Pull request skipped: " + permission.reason,
                next_action="merge_gate",
                resume_node="merge_gate",
                pull_request={"created": False, "reason": permission.reason},
            )
        plan = state.get("plan") or {}
        title = (plan.get("task_summary") or state.get("task") or "Factory task").splitlines()[0][:72]
        body = (
            f"{state.get('task')}\n\n"
            f"Task-Id: {state.get('task_id')}\n"
            f"Tests passed: {state.get('tests_passed')}\n"
            f"Review: {(state.get('review') or {}).get('decision')}\n"
        )
        result = create_pull_request(
            Path(state["repo_path"]),
            Path(state["workspace_path"]),
            state["branch"],
            state.get("base_branch") or "main",
            title,
            body,
        )
        self.rt.logger.event(event="pull_request", stage="pull_request", result=result)
        return self._step(
            state,
            "pull_request",
            result.get("url") or result.get("reason") or "Pull request draft written.",
            next_action="merge_gate",
            resume_node="merge_gate",
            pull_request=result,
            status="running",
        )

    async def merge_gate(self, state: FactoryState) -> dict:
        decided = human_decision(state, "merge")
        if decided is False:
            self.rt.logger.event(event="human_decision", stage="merge_gate", kind="merge", decision="rejected")
            return self._step(
                state,
                "merge_gate",
                "Merge was rejected. The task branch is preserved.",
                next_action="finalize",
                resume_node="finalize",
                pending_approval=None,
                merge_result={"merged": False, "reason": "human rejected the merge"},
                status="running",
            )
        evaluation = self.rt.permissions.evaluate_merge(
            tests_passed=bool(state.get("tests_passed")),
            review_decision=(state.get("review") or {}).get("decision"),
            human_approved=True if decided is True else None,
        )
        if evaluation.needs_human:
            return self._wait(
                state,
                "merge",
                "Approve merging this task branch? The factory will not push or commit directly to a protected branch.",
                "Waiting for human merge approval.",
            )
        if not evaluation.allowed:
            return self._step(
                state,
                "merge_gate",
                "Merge skipped: " + evaluation.reason,
                next_action="finalize",
                resume_node="finalize",
                pending_approval=None,
                merge_result={"merged": False, "reason": evaluation.reason},
                status="running",
            )
        result = merge_pull_request(
            Path(state["repo_path"]),
            state["branch"],
            self.rt.settings.workflow.git.protected_branches,
        )
        self.rt.logger.event(event="merge", stage="merge_gate", result=result)
        return self._step(
            state,
            "merge_gate",
            result.get("reason") or "Merge finished.",
            next_action="finalize",
            resume_node="finalize",
            pending_approval=None,
            merge_result=result,
            status="running",
        )

    async def finalize(self, state: FactoryState) -> dict:
        status = state.get("status")
        if status not in {"rejected", "failed", "incomplete"}:
            status = "completed"
        return self._finish(state, status, "finalize")

    async def halt(self, state: FactoryState) -> dict:
        status = state.get("status")
        if status not in {"rejected", "failed", "incomplete"}:
            status = "incomplete"
        resume = state.get("resume_node") if status == "failed" else "halt"
        update = self._finish(state, status, "halt")
        update["resume_node"] = resume
        return update

    def _finish(self, state: FactoryState, status: str, stage: str) -> dict:
        result = {
            "status": status,
            "task_id": state.get("task_id"),
            "branch": state.get("branch"),
            "base_branch": state.get("base_branch"),
            "commit": state.get("commit_sha"),
            "tests_executed": bool(state.get("tests_executed")),
            "tests_passed": bool(state.get("tests_passed")),
            "review_decision": (state.get("review") or {}).get("decision"),
            "iteration": state.get("iteration"),
            "modified_files": state.get("modified_files") or [],
            "push": state.get("push_result"),
            "pull_request": state.get("pull_request"),
            "merge": state.get("merge_result"),
            "error": state.get("error"),
        }
        self.rt.logger.event(event="workflow_finished", stage=stage, status=status)
        progress = list(state.get("progress") or [])
        progress.append(f"Workflow {status}.")
        return {
            "status": status,
            "stage": stage,
            "next_action": "end",
            "resume_node": stage,
            "pending_approval": None,
            "final_result": result,
            "progress": progress,
        }

    async def _analyze_tests(self, state: FactoryState, commands: list[str], results: list[dict], passed: bool) -> dict:
        provisional = dict(state)
        provisional["test_commands"] = commands
        provisional["test_results"] = results
        provisional["tests_passed"] = passed
        provisional["tests_executed"] = True
        try:
            agent = self._agent(provisional, "tester", TesterAgent, "tester_max_turns")
            report = await agent.analyze(tester_context(provisional, self.rt.settings.workflow.context_char_limit))
        except (AgentError, ProviderError) as exc:
            self.rt.logger.event(event="tester_analysis_failed", stage="test", error=redact(str(exc)))
            report = TestReport(
                summary="The factory executed the test command. The tester model did not return an analysis.",
                commands=commands,
                passed=passed,
                failures_are_environmental=False,
                analysis=redact(str(exc)),
            )
        dumped = report.model_dump()
        dumped["passed"] = passed
        return dumped

    def _agent(self, state: FactoryState, role: str, cls, turn_attribute: str):
        repo = Path(state["repo_path"])
        registry = build_agent_tools(
            role,
            repo,
            self.rt.permissions,
            self.rt.logger,
            command_timeout=self.rt.settings.workflow.command_timeout_seconds,
            approvals=state.get("approvals") or [],
            protected_branches=self.rt.settings.workflow.git.protected_branches,
        )
        system = build_system_prompt(
            load_prompt(self.rt.settings.root, role),
            state.get("project_instructions") or "",
            registry,
        )
        if self.rt.settings.workflow.log_prompts:
            self.rt.logger.event(event="prompt", agent=role, prompt=system)
        turns = getattr(self.rt.settings.workflow.agents, turn_attribute)
        provider = self.rt.providers.for_role(role)
        self.rt.logger.event(
            event="agent_start",
            agent=role,
            provider=provider.provider_name,
            model=provider.model,
            stage=role,
            iteration=state.get("iteration"),
        )
        return cls(provider, registry, system, turns, self.rt.logger)

    def _git(self, state: FactoryState) -> GitWorkspace:
        return GitWorkspace(Path(state["repo_path"]), self.rt.settings.workflow.git.protected_branches)

    def _manager(self) -> RepositoryManager:
        git_config = self.rt.settings.workflow.git
        return RepositoryManager(
            self.rt.settings.workspace_root,
            protected_branches=git_config.protected_branches,
            branch_prefix=git_config.branch_prefix,
        )

    def _after_push(self, state: FactoryState) -> str:
        del state
        if self.rt.permissions.check("create_pull_requests").allowed:
            return "pull_request"
        return "merge_gate"

    def _wait(self, state: FactoryState, kind: str, prompt: str, message: str) -> dict:
        pending = {
            "kind": kind,
            "prompt": prompt,
            "created_at": utcnow(),
        }
        self.rt.logger.event(event="approval_requested", stage=f"{kind}_gate", kind=kind)
        return self._step(
            state,
            "plan_gate" if kind == "plan" else "merge_gate",
            message,
            next_action="wait",
            resume_node="plan_gate" if kind == "plan" else "merge_gate",
            pending_approval=pending,
            status="awaiting_approval",
        )

    def _fail(self, state: FactoryState, stage: str, message: str, **extra) -> dict:
        self.rt.logger.event(event="stage_failed", stage=stage, error=message)
        resume = extra.pop("resume_node", stage)
        return self._step(
            state,
            stage,
            f"{stage} failed: {message}",
            next_action="halt",
            resume_node=resume,
            status="failed",
            error=message,
            **extra,
        )

    def _step(self, state: FactoryState, stage: str, message: str, **updates) -> dict:
        progress = list(state.get("progress") or [])
        progress.append(message)
        payload = {"stage": stage, "progress": progress}
        payload.update(updates)
        self.rt.logger.event(event="stage", stage=stage, message=message, status=payload.get("status"))
        return payload
