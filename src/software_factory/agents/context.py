"""Build the user message for each agent.

Each builder copies only the fields that role needs. Anything else in the
workflow state, including secrets accidentally stored there, stays out.
"""

from __future__ import annotations

import json

from software_factory.util import clip


def planner_input(state: dict, limit: int) -> str:
    context = state.get("repository_context") or {}
    payload = {
        "task": state.get("task"),
        "repository": {
            "file_tree": context.get("file_tree"),
            "markers": context.get("markers"),
            "likely_test_commands": context.get("likely_test_commands"),
            "readme_excerpt": context.get("readme_excerpt"),
        },
    }
    return clip(json.dumps(payload, indent=2), limit)


def developer_input(state: dict, limit: int) -> str:
    context = state.get("repository_context") or {}
    payload = {
        "task": state.get("task"),
        "iteration": state.get("iteration"),
        "max_iterations": state.get("max_iterations"),
        "plan": state.get("plan"),
        "modified_files": state.get("modified_files") or [],
        "file_tree": context.get("file_tree"),
        "review_feedback": _review_feedback(state),
        "test_results": _shrink_results(state.get("test_results") or []),
    }
    return clip(json.dumps(payload, indent=2), limit)


def tester_context(state: dict, limit: int) -> str:
    plan = state.get("plan") or {}
    payload = {
        "task": state.get("task"),
        "testing_strategy": plan.get("testing_strategy"),
        "modified_files": state.get("modified_files") or [],
        "discovered_commands": state.get("test_commands") or [],
        "executed_results": _shrink_results(state.get("test_results") or []),
        "note": (
            "The workflow already executed the primary test command when one could be discovered. "
            "Judge the exit code in executed_results. Do not claim success that the exit code contradicts."
        ),
    }
    return clip(json.dumps(payload, indent=2), limit)


def reviewer_input(state: dict, diff: str, limit: int) -> str:
    plan = state.get("plan") or {}
    payload = {
        "task": state.get("task"),
        "acceptance_criteria": plan.get("acceptance_criteria") or [],
        "testing_strategy": plan.get("testing_strategy"),
        "developer_report": state.get("developer_report"),
        "tests_executed": state.get("tests_executed"),
        "tests_passed": state.get("tests_passed"),
        "test_results": _shrink_results(state.get("test_results") or [], output_limit=3_000),
        "diff": diff,
    }
    return clip(json.dumps(payload, indent=2), limit)


def _review_feedback(state: dict) -> dict | None:
    review = state.get("review")
    if not review:
        return None
    if review.get("decision") == "APPROVED":
        return None
    return review


def _shrink_results(results: list[dict], output_limit: int = 4_000) -> list[dict]:
    shrunk: list[dict] = []
    for item in results:
        copy = dict(item)
        output = copy.get("output")
        if isinstance(output, str):
            copy["output"] = clip(output, output_limit)
        shrunk.append(copy)
    return shrunk
