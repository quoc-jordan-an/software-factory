"""Typer commands for the software factory."""

from __future__ import annotations

import asyncio
import json
import os
import select
import sys
from pathlib import Path

import typer

from software_factory import __version__
from software_factory.config.loader import apply_workspace_override, collect_startup_errors, load_settings
from software_factory.config.schema import ROLES
from software_factory.exceptions import ConfigError, SoftwareFactoryError
from software_factory.issues import GhIssueTracker, IssueCommandError, TaskOutcome, run_issue_pass
from software_factory.logging_utils import configure_logging
from software_factory.providers.factory import ProviderFactory
from software_factory.repository.git import GitWorkspace
from software_factory.security.approval import interpret_approval_response
from software_factory.util import new_task_id
from software_factory.workflow.persistence import StateStore
from software_factory.workflow.present import format_plan, format_result
from software_factory.workflow.runner import WorkflowRunner, exit_code_for

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Multi-agent software factory.")


@app.callback()
def main() -> None:
    """Implement a task in a Git repository with planner, developer, tester, and reviewer agents."""


@app.command()
def run(
    repo: str = typer.Option(..., "--repo", help="Local path or Git URL of the target repository."),
    task: str = typer.Option(..., "--task", help="What the factory should change."),
    config_dir: Path | None = typer.Option(None, "--config-dir", help="Directory with models, autonomy, and workflow YAML."),
    workspace: Path | None = typer.Option(None, "--workspace", help="Directory for isolated task workspaces."),
    task_id: str | None = typer.Option(None, "--task-id", help="Use this task id instead of generating one."),
) -> None:
    """Run a task until it finishes or needs a human decision."""

    configure_logging()
    settings = _settings(config_dir, workspace)
    _require_providers(settings)
    chosen = task_id or new_task_id()
    typer.echo(f"Task ID: {chosen}")
    runner = WorkflowRunner(settings)
    try:
        state = asyncio.run(runner.start(repo, task, chosen))
        state = _interactive_approvals(runner, state)
    except SoftwareFactoryError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    _print_outcome(state)
    raise typer.Exit(exit_code_for(state))


@app.command()
def issues(
    repo: str = typer.Option(..., "--repo", help="GitHub URL of the target repository."),
) -> None:
    """Take ready GitHub issues on a target repository, one at a time."""

    configure_logging()

    def prepare() -> None:
        _require_providers(_settings(None, None))

    try:
        code = run_issue_pass(repo, GhIssueTracker(), _start_queued_task, prepare)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    except IssueCommandError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    raise typer.Exit(code)


def _start_queued_task(repo: str, task: str, task_id: str) -> TaskOutcome:
    """Start the existing factory for one claimed issue and do not ask for approval."""

    typer.echo(f"Task ID: {task_id}")
    try:
        settings = _settings(None, None)
        workflow = WorkflowRunner(settings)
        state = asyncio.run(workflow.start(repo, task, task_id))
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:
        typer.echo(f"Error: {exc}", err=True)
        return TaskOutcome(task_id, 1)
    _print_outcome(state)
    return TaskOutcome(str(state.get("task_id") or task_id), exit_code_for(state))


@app.command("config")
def show_config(
    config_dir: Path | None = typer.Option(None, "--config-dir"),
) -> None:
    """Show the resolved configuration without secrets."""

    settings = _settings(config_dir, None)
    typer.echo(f"Factory root: {settings.root}")
    typer.echo(f"Config directory: {settings.config_dir}")
    typer.echo(f"Workspace root: {settings.workspace_root}")
    typer.echo(f"Autonomy: {settings.autonomy.level}")
    typer.echo(f"Max iterations: {min(settings.workflow.max_iterations, settings.autonomy.requirements.max_iterations)}")
    typer.echo(f"Plan approval: {settings.workflow.require_plan_approval}")
    typer.echo("Models:")
    for role in ROLES:
        spec = settings.models.for_role(role)
        typer.echo(
            f"  {role}: provider={spec.provider} model={spec.model} "
            f"temperature={spec.temperature} max_output_tokens={spec.max_output_tokens}"
        )
    typer.echo("Credentials:")
    for name in ("XAI_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        typer.echo(f"  {name}: {'set' if os.environ.get(name) else 'missing'}")
    typer.echo(f"  OLLAMA_HOST: {os.environ.get('OLLAMA_HOST', 'http://127.0.0.1:11434')}")
    typer.echo("Permissions:")
    for name, enabled in settings.autonomy.permissions.model_dump().items():
        typer.echo(f"  {name}: {enabled}")


@app.command()
def providers(
    config_dir: Path | None = typer.Option(None, "--config-dir"),
    live: bool = typer.Option(True, "--live/--offline", help="Contact local and hosted providers."),
) -> None:
    """Check whether each configured provider can be used."""

    settings = _settings(config_dir, None)
    factory = ProviderFactory(settings)
    failed = False
    for role in ROLES:
        spec = settings.models.for_role(role)
        provider = factory.for_role(role)
        if live:
            status = asyncio.run(provider.healthcheck())
        else:
            try:
                if spec.provider != "ollama":
                    provider.validate_ready()
                detail = "configuration accepted"
                ok = True
            except SoftwareFactoryError as exc:
                detail = str(exc)
                ok = False
            typer.echo(f"{role}: {spec.provider}/{spec.model} {'ok' if ok else 'UNAVAILABLE'} — {detail}")
            failed = failed or not ok
            continue
        typer.echo(f"{role}: {spec.provider}/{spec.model} {'ok' if status.ok else 'UNAVAILABLE'} — {status.detail}")
        failed = failed or not status.ok
    raise typer.Exit(1 if failed else 0)


@app.command()
def status(
    task_id: str | None = typer.Argument(None),
    workspace: Path | None = typer.Option(None, "--workspace"),
    config_dir: Path | None = typer.Option(None, "--config-dir"),
) -> None:
    """List tasks, or show one task's stage, iteration, and approval state."""

    store = _store(config_dir, workspace)
    if task_id is None:
        tasks = store.list_tasks()
        if not tasks:
            typer.echo("No tasks.")
            return
        for task in tasks:
            pending = task.get("pending_approval") or {}
            typer.echo(
                f"{task.get('task_id')}  status={task.get('status')}  stage={task.get('stage')}  "
                f"iteration={task.get('iteration')}  pending={pending.get('kind') or '-'}"
            )
        return
    state = _load(store, task_id)
    _print_outcome(state)


@app.command()
def resume(
    task_id: str = typer.Argument(...),
    workspace: Path | None = typer.Option(None, "--workspace"),
    config_dir: Path | None = typer.Option(None, "--config-dir"),
) -> None:
    """Continue a task from its last saved stage."""

    configure_logging()
    settings = _settings(config_dir, workspace)
    runner = WorkflowRunner(settings)
    try:
        state = asyncio.run(runner.resume(task_id))
        state = _interactive_approvals(runner, state)
    except SoftwareFactoryError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    _print_outcome(state)
    raise typer.Exit(exit_code_for(state))


@app.command()
def inspect(
    task_id: str = typer.Argument(...),
    workspace: Path | None = typer.Option(None, "--workspace"),
    config_dir: Path | None = typer.Option(None, "--config-dir"),
) -> None:
    """Show the saved state and recent log events for a task."""

    store = _store(config_dir, workspace)
    state = _load(store, task_id)
    _print_outcome(state)
    if state.get("plan"):
        typer.echo("\nPlan:\n" + format_plan(state["plan"]))
    if state.get("progress"):
        typer.echo("\nProgress:")
        for line in state["progress"]:
            typer.echo(f"  - {line}")
    events = Path(state["workspace_path"]) / "events.jsonl" if state.get("workspace_path") else None
    if events and events.is_file():
        lines = events.read_text(encoding="utf-8").splitlines()[-15:]
        typer.echo("\nRecent events:")
        for line in lines:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            typer.echo(
                f"  {payload.get('ts')} {payload.get('event')} "
                f"stage={payload.get('stage', '')} agent={payload.get('agent', '')}"
            )


@app.command()
def diff(
    task_id: str = typer.Argument(...),
    workspace: Path | None = typer.Option(None, "--workspace"),
    config_dir: Path | None = typer.Option(None, "--config-dir"),
) -> None:
    """Show the task branch diff against its base branch."""

    store = _store(config_dir, workspace)
    state = _load(store, task_id)
    repo = state.get("repo_path")
    if not repo:
        typer.echo("This task has no workspace yet.", err=True)
        raise typer.Exit(1)
    git = GitWorkspace(Path(repo))
    base = state.get("base_branch") or "main"
    committed = git.run(["diff", "--stat", f"{base}...HEAD"], check=False)
    working = git.run(["diff", "--stat"], check=False)
    typer.echo(f"Branch: {git.current_branch()}  base: {base}")
    typer.echo(committed.stdout or "(no commits ahead of the base branch)")
    if working.stdout.strip():
        typer.echo("Uncommitted:\n" + working.stdout)
    full = git.run(["diff", f"{base}...HEAD"], check=False)
    if full.stdout:
        typer.echo(full.stdout)


@app.command()
def approve(
    task_id: str = typer.Argument(...),
    comment: str = typer.Option("", "--comment"),
    workspace: Path | None = typer.Option(None, "--workspace"),
    config_dir: Path | None = typer.Option(None, "--config-dir"),
) -> None:
    """Explicitly approve the task's pending request and continue."""

    _decide(task_id, "approved", comment, workspace, config_dir)


@app.command()
def reject(
    task_id: str = typer.Argument(...),
    comment: str = typer.Option("", "--comment"),
    workspace: Path | None = typer.Option(None, "--workspace"),
    config_dir: Path | None = typer.Option(None, "--config-dir"),
) -> None:
    """Explicitly reject the task's pending request."""

    _decide(task_id, "rejected", comment, workspace, config_dir)


@app.command()
def version() -> None:
    """Print the factory version."""

    typer.echo(__version__)


def _decide(task_id: str, decision: str, comment: str, workspace: Path | None, config_dir: Path | None) -> None:
    configure_logging()
    settings = _settings(config_dir, workspace)
    runner = WorkflowRunner(settings)
    try:
        state = asyncio.run(runner.decide(task_id, decision, comment))
        state = _interactive_approvals(runner, state)
    except SoftwareFactoryError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    _print_outcome(state)
    raise typer.Exit(exit_code_for(state))


def _interactive_approvals(runner: WorkflowRunner, state: dict) -> dict:
    for _ in range(5):
        if state.get("status") != "awaiting_approval":
            return state
        if not sys.stdin.isatty():
            return state
        pending = state.get("pending_approval") or {}
        typer.echo(pending.get("prompt") or "Approval required.")
        typer.echo("Type 'approve' or 'reject'. Any other response is not approval.")
        line = _read_line(runner.settings.workflow.approval_timeout_seconds)
        interpreted = interpret_approval_response(line)
        if interpreted not in {"approved", "rejected"}:
            typer.echo("No approval recorded. The task is still waiting.")
            return state
        state = asyncio.run(runner.decide(state["task_id"], interpreted, ""))
    return state


def _read_line(timeout: float) -> str | None:
    if not sys.stdin.isatty():
        return None
    if timeout > 0:
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        if not ready:
            return None
        return sys.stdin.readline()
    try:
        return input()
    except EOFError:
        return None


def _print_outcome(state: dict) -> None:
    typer.echo(f"Task ID: {state.get('task_id')}")
    typer.echo(f"Status: {state.get('status')}  stage: {state.get('stage')}  iteration: {state.get('iteration')}")
    pending = state.get("pending_approval")
    if pending:
        typer.echo(f"Pending approval: {pending.get('kind')}")
        typer.echo(f"Approve: factory approve {state.get('task_id')}")
        typer.echo(f"Reject: factory reject {state.get('task_id')}")
    if state.get("tests_executed") or state.get("test_results"):
        typer.echo(f"Tests passed: {state.get('tests_passed')}")
    review = state.get("review") or {}
    if review.get("decision"):
        typer.echo(f"Review: {review['decision']}")
    if state.get("final_result"):
        typer.echo("")
        typer.echo(format_result(state["final_result"]))
    elif state.get("error"):
        typer.echo(f"Error: {state['error']}")


def _require_providers(settings) -> None:
    errors = collect_startup_errors(settings, live=True)
    if not errors:
        return
    typer.echo("Provider configuration is not usable:", err=True)
    for error in errors:
        typer.echo(f"  - {error}", err=True)
    raise typer.Exit(1)


def _settings(config_dir: Path | None, workspace: Path | None):
    try:
        settings = load_settings(config_dir)
        return apply_workspace_override(settings, workspace)
    except ConfigError as exc:
        typer.echo(f"Configuration error:\n{exc}", err=True)
        raise typer.Exit(1) from exc


def _store(config_dir: Path | None, workspace: Path | None) -> StateStore:
    settings = _settings(config_dir, workspace)
    return StateStore(settings.workspace_root)


def _load(store: StateStore, task_id: str) -> dict:
    try:
        return store.load(task_id)
    except SoftwareFactoryError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
