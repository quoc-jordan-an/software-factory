import asyncio
import json

import pytest

from software_factory.agents.context import developer_input, planner_input, reviewer_input
from software_factory.agents.context import tester_context as build_tester_context
from software_factory.agents.parsing import parse_agent_action
from software_factory.agents.planner import PlannerAgent
from software_factory.agents.prompts import build_system_prompt, load_prompt
from software_factory.agents.schemas import ImplementationPlan
from software_factory.exceptions import AgentError
from software_factory.paths import factory_root
from software_factory.providers.mock import MockProvider
from software_factory.tools.base import ToolRegistry


def test_prompts_declare_the_required_contract():
    root = factory_root()
    for name in ("planner", "developer", "tester", "reviewer"):
        text = load_prompt(root, name).lower()
        for heading in (
            "role",
            "responsibilities",
            "expected input",
            "expected output",
            "constraints",
            "tool usage",
            "errors",
        ):
            assert heading in text


def test_system_prompt_explicitly_includes_agents_md():
    system = build_system_prompt("ROLE TEXT", "Use pytest and small functions.", ToolRegistry())
    assert "ROLE TEXT" in system
    assert "Use pytest and small functions." in system
    assert "AGENTS.md" in system
    assert "Factory safety rules win" in system


def test_context_builders_do_not_leak_unrelated_state():
    state = {
        "task": "Add validation",
        "OPENAI_API_KEY": "sk-test-secret",
        "repository_context": {"file_tree": ["src/app.py"], "markers": {"python": True}},
        "plan": {"acceptance_criteria": ["rows validate"]},
        "review": {"decision": "CHANGES_REQUESTED", "summary": "fix the parser"},
        "test_results": [{"command": "python -m pytest", "exit_code": 1, "output": "failed"}],
        "developer_report": {"summary": "wrote the parser"},
        "tests_passed": False,
        "tests_executed": True,
        "iteration": 2,
        "max_iterations": 3,
        "modified_files": ["src/app.py"],
    }
    for payload in (
        planner_input(state, 8000),
        developer_input(state, 8000),
        build_tester_context(state, 8000),
        reviewer_input(state, "diff", 8000),
    ):
        assert "sk-test-secret" not in payload
        assert "OPENAI_API_KEY" not in payload
    assert "Add validation" in planner_input(state, 8000)
    assert "fix the parser" in developer_input(state, 8000)
    assert "failed" in build_tester_context(state, 8000)
    assert "wrote the parser" in reviewer_input(state, "diff", 8000)


def test_structured_output_and_fenced_json():
    raw = """```json
    {"task_summary": "Add validation", "steps": [{"title": "Edit", "details": "Update the loader"}]}
    ```"""
    action = parse_agent_action(raw, ImplementationPlan)
    assert action.action == "final"
    assert action.output is not None
    assert action.output["task_summary"] == "Add validation"


def test_agent_failure_after_invalid_responses():
    provider = MockProvider(model="planner", responses=["not json", "still not json"])
    agent = PlannerAgent(provider, ToolRegistry(), "prompt", max_turns=2, logger=None)
    with pytest.raises(AgentError):
        asyncio.run(agent.create_plan("{}"))


def test_agent_can_call_a_tool_then_finish(tmp_path):
    (tmp_path / "README.md").write_text("hello\n", encoding="utf-8")
    from software_factory.security.permissions import PermissionManager
    from software_factory.config.schema import AutonomyConfig, PermissionsConfig, RequirementsConfig
    from software_factory.tools.registry import build_agent_tools

    permissions = PermissionManager(
        AutonomyConfig(
            level="supervised",
            permissions=PermissionsConfig(),
            requirements=RequirementsConfig(),
        )
    )
    registry = build_agent_tools("planner", tmp_path, permissions, None, command_timeout=5)
    final = json.dumps(
        {
            "action": "final",
            "output": {
                "task_summary": "Read the readme",
                "repository_findings": ["README exists"],
                "steps": [{"title": "None", "details": "No code change"}],
                "files_to_modify": [],
                "testing_strategy": "none",
                "risks": [],
                "acceptance_criteria": ["readme was read"],
            },
        }
    )
    tool = json.dumps({"action": "tool", "calls": [{"name": "read_file", "arguments": {"path": "README.md"}}]})
    provider = MockProvider(model="planner", responses=[tool, final])
    agent = PlannerAgent(provider, registry, "prompt", max_turns=4, logger=None)
    plan = asyncio.run(agent.create_plan('{"task": "look"}'))
    assert plan.repository_findings == ["README exists"]
    assert len(provider.calls) == 2
