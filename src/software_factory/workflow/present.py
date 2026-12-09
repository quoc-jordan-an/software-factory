"""Human-readable renderings of plans and final results."""

from __future__ import annotations


def format_plan(plan: dict | None) -> str:
    if not plan:
        return "(no plan)"
    lines = [plan.get("task_summary") or "(no summary)", "", "Steps:"]
    steps = plan.get("steps") or []
    if not steps:
        lines.append("  (none)")
    for index, step in enumerate(steps, start=1):
        lines.append(f"  {index}. {step.get('title')}: {step.get('details')}")
    files = plan.get("files_to_modify") or []
    lines.extend(["", "Files: " + (", ".join(files) if files else "(none)")])
    lines.append("Tests: " + (plan.get("testing_strategy") or "(none)"))
    lines.append("Risks:")
    for risk in plan.get("risks") or ["(none)"]:
        lines.append(f"  - {risk}")
    lines.append("Acceptance criteria:")
    for item in plan.get("acceptance_criteria") or ["(none)"]:
        lines.append(f"  - {item}")
    return "\n".join(lines)


def format_result(result: dict | None) -> str:
    if not result:
        return "No result recorded."
    lines = [
        f"Status: {result.get('status')}",
        f"Branch: {result.get('branch')} (from {result.get('base_branch')})",
        f"Iteration: {result.get('iteration')}",
        f"Tests executed: {result.get('tests_executed')}",
        f"Tests passed: {result.get('tests_passed')}",
        f"Review: {result.get('review_decision')}",
        f"Commit: {result.get('commit') or '(none)'}",
    ]
    push = result.get("push") or {}
    pull_request = result.get("pull_request") or {}
    merge = result.get("merge") or {}
    lines.append(f"Push: {push.get('reason') or ('pushed' if push.get('pushed') else '(not run)')}")
    if pull_request:
        lines.append(
            "Pull request: "
            + (pull_request.get("url") or pull_request.get("reason") or "draft only")
        )
    if merge:
        lines.append("Merge: " + ("merged" if merge.get("merged") else merge.get("reason") or "not merged"))
    if result.get("error"):
        lines.append(f"Error: {result['error']}")
    files = result.get("modified_files") or []
    if files:
        lines.append("Files: " + ", ".join(files))
    return "\n".join(lines)
