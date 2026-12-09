"""Structured results the agents must return."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PlanStep(BaseModel):
    title: str
    details: str


class ImplementationPlan(BaseModel):
    task_summary: str
    repository_findings: list[str] = Field(default_factory=list)
    steps: list[PlanStep] = Field(default_factory=list)
    files_to_modify: list[str] = Field(default_factory=list)
    testing_strategy: str = ""
    risks: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)


class DeveloperReport(BaseModel):
    summary: str
    files_changed: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    notes: str = ""


class TestReport(BaseModel):
    summary: str
    commands: list[str] = Field(default_factory=list)
    passed: bool
    failures_are_environmental: bool = False
    analysis: str = ""
    suggested_tests: list[str] = Field(default_factory=list)


class ReviewFinding(BaseModel):
    severity: Literal["info", "warning", "error"] = "warning"
    file: str = ""
    line: int | None = None
    message: str


class ReviewResult(BaseModel):
    decision: Literal["APPROVED", "CHANGES_REQUESTED", "REJECTED"]
    summary: str
    findings: list[ReviewFinding] = Field(default_factory=list)
    acceptance_criteria_met: list[str] = Field(default_factory=list)
    acceptance_criteria_unmet: list[str] = Field(default_factory=list)
