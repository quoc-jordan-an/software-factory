import asyncio
import json
import subprocess
from pathlib import Path

from software_factory.providers.factory import ProviderFactory
from software_factory.providers.mock import MockProvider
from software_factory.repository.git import GitWorkspace
from software_factory.workflow.runner import WorkflowRunner
from tests.conftest import git, init_repo

APP = "def answer():\n    return {value}\n"
TEST = "from app import answer\n\ndef test_answer():\n    assert answer() == {value}\n"


def test_successful_run_commits_on_a_task_branch_and_preserves_the_source(tmp_path: Path, settings):
    source = init_repo(tmp_path / "source")
    (source / "notes.txt").write_text("keep me\n", encoding="utf-8")
    runner = WorkflowRunner(settings, _providers(_happy_scripts()))
    state = asyncio.run(runner.start(str(source), "Add answer() that returns 1 and a unit test."))

    assert state["status"] == "completed"
    assert state["tests_executed"] is True
    assert state["tests_passed"] is True
    assert state["review"]["decision"] == "APPROVED"
    assert state["commit_sha"]
    assert state["branch"] != "main"
    assert state["merge_result"]["merged"] is False
    assert "disabled" in state["merge_result"]["reason"]
    repo = Path(state["repo_path"])
    assert "return 1" in (repo / "app.py").read_text(encoding="utf-8")
    assert GitWorkspace(repo).current_branch() == state["branch"]
    main_tree = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "main"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "app.py" not in main_tree.stdout
    assert (source / "notes.txt").read_text(encoding="utf-8") == "keep me\n"
    assert "factory/" not in git(source, "branch", "--list").stdout
    events = (Path(state["workspace_path"]) / "events.jsonl").read_text(encoding="utf-8")
    assert "tests_executed" in events
    assert "review_decision" in events


def test_cleanup_on_success_removes_the_checkout_and_keeps_the_log(tmp_path: Path, settings):
    settings.workflow.workspace.cleanup_on_success = True
    source = init_repo(tmp_path / "source")
    runner = WorkflowRunner(settings, _providers(_happy_scripts()))
    state = asyncio.run(runner.start(str(source), "Add answer() that returns 1 and a unit test."))
    workspace = Path(state["workspace_path"])
    assert state["status"] == "completed"
    assert state["checkout_removed"] is True
    assert state["repo_path"] is None
    assert not (workspace / "repo").exists()
    assert (workspace / "state.json").is_file()
    assert (workspace / "events.jsonl").is_file()
    assert (source / "README.md").read_text(encoding="utf-8") == "example project\n"


def test_reviewer_feedback_causes_another_iteration(tmp_path: Path, settings):
    source = init_repo(tmp_path / "source")
    scripts = _happy_scripts(value=1)
    scripts["developer"].extend(_developer_round(2))
    scripts["reviewer"] = [
        _final(
            {
                "decision": "CHANGES_REQUESTED",
                "summary": "Return 2 instead of 1.",
                "findings": [{"severity": "error", "file": "app.py", "line": 2, "message": "wrong value"}],
                "acceptance_criteria_met": [],
                "acceptance_criteria_unmet": ["return 2"],
            }
        ),
        _final(
            {
                "decision": "APPROVED",
                "summary": "The updated value matches the request.",
                "findings": [],
                "acceptance_criteria_met": ["return 2"],
                "acceptance_criteria_unmet": [],
            }
        ),
    ]
    runner = WorkflowRunner(settings, _providers(scripts))
    state = asyncio.run(runner.start(str(source), "Make answer() return 2."))
    assert state["status"] == "completed"
    assert state["iteration"] == 2
    assert len(state["reviews"]) == 2
    assert "return 2" in Path(state["repo_path"], "app.py").read_text(encoding="utf-8")
    assert state["tests_passed"] is True


def test_iteration_limit_stops_without_claiming_success(tmp_path: Path, settings):
    settings.workflow.max_iterations = 2
    settings.autonomy.requirements.max_iterations = 2
    source = init_repo(tmp_path / "source")
    scripts = _happy_scripts()
    scripts["developer"].extend(_developer_round(1))
    scripts["reviewer"] = [
        _final(
            {
                "decision": "CHANGES_REQUESTED",
                "summary": "Still wrong.",
                "findings": [{"severity": "error", "file": "app.py", "line": 2, "message": "no"}],
                "acceptance_criteria_met": [],
                "acceptance_criteria_unmet": ["done"],
            }
        )
    ] * 2
    runner = WorkflowRunner(settings, _providers(scripts))
    state = asyncio.run(runner.start(str(source), "Keep changing answer()."))
    assert state["status"] == "incomplete"
    assert state["final_result"]["status"] == "incomplete"
    assert "iteration limit" in (state.get("error") or "").lower()
    assert Path(state["repo_path"], "app.py").exists()
    assert GitWorkspace(Path(state["repo_path"])).current_branch().startswith("factory/")


def test_interrupted_plan_approval_can_resume(tmp_path: Path, settings):
    settings.workflow.require_plan_approval = True
    source = init_repo(tmp_path / "source")
    providers = _providers(_happy_scripts())
    first = WorkflowRunner(settings, providers)
    paused = asyncio.run(first.start(str(source), "Add answer() that returns 1 and a unit test."))
    assert paused["status"] == "awaiting_approval"
    assert paused["pending_approval"]["kind"] == "plan"
    assert not Path(paused["repo_path"], "app.py").exists()

    second = WorkflowRunner(settings, providers)
    finished = asyncio.run(second.decide(paused["task_id"], "approved", "looks right"))
    assert finished["status"] == "completed"
    assert finished["tests_passed"] is True
    assert any(item["decision"] == "approved" and item["kind"] == "plan" for item in finished["approvals"])


def test_invalid_model_output_fails_the_workflow(tmp_path: Path, settings):
    settings.workflow.agents.planner_max_turns = 1
    source = init_repo(tmp_path / "source")
    scripts = _happy_scripts()
    scripts["planner"] = ["this is not json"]
    runner = WorkflowRunner(settings, _providers(scripts))
    state = asyncio.run(runner.start(str(source), "Do something."))
    assert state["status"] == "failed"
    assert state["final_result"]["status"] == "failed"
    resumed = asyncio.run(WorkflowRunner(settings, _providers(scripts)).resume(state["task_id"]))
    assert resumed["status"] == "failed"


def test_approval_cannot_bypass_failed_tests(tmp_path: Path, settings):
    settings.workflow.max_iterations = 1
    settings.autonomy.requirements.max_iterations = 1
    settings.autonomy.permissions.modify_files = False
    source = init_repo(tmp_path / "source")
    runner = WorkflowRunner(settings, _providers(_happy_scripts()))
    state = asyncio.run(runner.start(str(source), "Add answer()."))
    assert state["status"] == "incomplete"
    assert state["tests_passed"] is False
    assert state.get("commit_sha") in {None, ""}
    assert not Path(state["repo_path"], "app.py").exists()


def _providers(scripts: dict[str, list[str]]) -> ProviderFactory:
    from software_factory.config.loader import load_settings

    overrides = {role: MockProvider(model=role, responses=list(items)) for role, items in scripts.items()}
    return ProviderFactory(load_settings(), overrides)


def _happy_scripts(value: int = 1) -> dict[str, list[str]]:
    return {
        "planner": [_final(_plan())],
        "developer": _developer_round(value),
        "tester": [
            _final(
                {
                    "summary": "Reviewed the pytest output.",
                    "commands": ["python -m pytest"],
                    "passed": True,
                    "failures_are_environmental": False,
                    "analysis": "The factory recorded the exit code.",
                    "suggested_tests": [],
                }
            )
        ],
        "reviewer": [
            _final(
                {
                    "decision": "APPROVED",
                    "summary": "The change matches the task and the tests passed.",
                    "findings": [{"severity": "info", "file": "app.py", "line": 2, "message": "return value is explicit"}],
                    "acceptance_criteria_met": ["pytest passes"],
                    "acceptance_criteria_unmet": [],
                }
            )
        ],
    }


def _developer_round(value: int) -> list[str]:
    return [
        _tool("write_file", {"path": "app.py", "content": APP.format(value=value)}),
        _tool("write_file", {"path": "tests/test_app.py", "content": TEST.format(value=value)}),
        _final(
            {
                "summary": f"answer() returns {value}",
                "files_changed": ["app.py", "tests/test_app.py"],
                "decisions": ["covered the return value with pytest"],
                "notes": "",
            }
        ),
    ]


def _plan() -> dict:
    return {
        "task_summary": "Add a tested answer function",
        "repository_findings": ["Small repository with a README"],
        "steps": [{"title": "Add the function", "details": "Create app.py and a unit test"}],
        "files_to_modify": ["app.py", "tests/test_app.py"],
        "testing_strategy": "Run pytest.",
        "risks": [],
        "acceptance_criteria": ["pytest passes"],
    }


def _final(payload: dict) -> str:
    return json.dumps({"action": "final", "output": payload})


def _tool(name: str, arguments: dict) -> str:
    return json.dumps({"action": "tool", "calls": [{"name": name, "arguments": arguments}]})
