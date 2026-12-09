"""Pydantic models for the YAML configuration files."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from software_factory.providers.base import KNOWN_PROVIDERS

ROLES: tuple[str, ...] = ("planner", "developer", "tester", "reviewer")

_AUTONOMY_LEVELS = {
    "supervised": "supervised",
    "semi-autonomous": "semi-autonomous",
    "semi_autonomous": "semi-autonomous",
    "semiautonomous": "semi-autonomous",
    "fully-autonomous": "fully-autonomous",
    "fully_autonomous": "fully-autonomous",
    "fully autonomous": "fully-autonomous",
}


class ModelRoleConfig(BaseModel):
    provider: str
    model: str
    temperature: float = 0.2
    max_output_tokens: int = Field(default=4096, ge=1, le=200_000)
    base_url: str | None = None
    api_key_env: str | None = None
    script_path: str | None = None

    @field_validator("provider")
    @classmethod
    def provider_must_be_known(cls, value: str) -> str:
        if value not in KNOWN_PROVIDERS:
            known = ", ".join(sorted(KNOWN_PROVIDERS))
            raise ValueError(f"unknown provider '{value}'. Known providers: {known}")
        return value

    @field_validator("model")
    @classmethod
    def model_must_be_present(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("model name cannot be empty")
        return value.strip()

    @field_validator("temperature")
    @classmethod
    def temperature_range(cls, value: float) -> float:
        if not 0 <= value <= 2:
            raise ValueError("temperature must be between 0 and 2")
        return value

    @field_validator("base_url")
    @classmethod
    def base_url_scheme(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not (value.startswith("http://") or value.startswith("https://")):
            raise ValueError("base_url must start with http:// or https://")
        return value.rstrip("/")


class ModelsConfig(BaseModel):
    planner: ModelRoleConfig
    developer: ModelRoleConfig
    tester: ModelRoleConfig
    reviewer: ModelRoleConfig

    def for_role(self, role: str) -> ModelRoleConfig:
        if role not in ROLES:
            raise KeyError(role)
        return getattr(self, role)


class ModelsFile(BaseModel):
    models: ModelsConfig


class PermissionsConfig(BaseModel):
    read_files: bool = True
    modify_files: bool = True
    run_commands: bool = True
    run_tests: bool = True
    create_branches: bool = True
    commit_changes: bool = True
    push_branches: bool = True
    create_pull_requests: bool = True
    merge_to_main: bool = False
    deploy_to_production: bool = False


class RequirementsConfig(BaseModel):
    tests_must_pass: bool = True
    reviewer_must_approve: bool = True
    max_iterations: int = Field(default=3, ge=1, le=20)
    require_human_approval_before_merge: bool = True
    require_human_approval_before_deploy: bool = True


class AutonomyConfig(BaseModel):
    level: str
    permissions: PermissionsConfig
    requirements: RequirementsConfig

    @field_validator("level")
    @classmethod
    def normalize_level(cls, value: str) -> str:
        normalized = _AUTONOMY_LEVELS.get(value.strip().lower())
        if normalized is None:
            allowed = "supervised, semi-autonomous, fully-autonomous"
            raise ValueError(f"unknown autonomy level '{value}'. Expected one of: {allowed}")
        return normalized


class AutonomyFile(BaseModel):
    autonomy: AutonomyConfig


class AgentLimits(BaseModel):
    max_turns: int = Field(default=12, ge=1, le=40)
    planner_max_turns: int = Field(default=6, ge=1, le=40)
    developer_max_turns: int = Field(default=12, ge=1, le=40)
    tester_max_turns: int = Field(default=6, ge=1, le=40)
    reviewer_max_turns: int = Field(default=4, ge=1, le=40)


class TestBehavior(BaseModel):
    fail_on_missing_tests: bool = True


class WorkspaceBehavior(BaseModel):
    root: str = "workspaces"
    cleanup_on_success: bool = False


class GitBehavior(BaseModel):
    protected_branches: list[str] = Field(default_factory=lambda: ["main", "master"])
    branch_prefix: str = "factory"
    remote: str = "origin"

    @field_validator("branch_prefix")
    @classmethod
    def prefix_is_safe(cls, value: str) -> str:
        if not value or "/" in value or value.startswith("-") or ".." in value:
            raise ValueError("branch_prefix must be a single safe path segment")
        return value


class WorkflowConfig(BaseModel):
    max_iterations: int = Field(default=3, ge=1, le=20)
    require_plan_approval: bool = False
    llm_timeout_seconds: float = Field(default=120, gt=0, le=3600)
    command_timeout_seconds: float = Field(default=120, gt=0, le=3600)
    approval_timeout_seconds: float = Field(default=0, ge=0, le=3600)
    log_prompts: bool = False
    diff_char_limit: int = Field(default=20_000, ge=1000, le=200_000)
    context_char_limit: int = Field(default=16_000, ge=1000, le=200_000)
    agents: AgentLimits = Field(default_factory=AgentLimits)
    test: TestBehavior = Field(default_factory=TestBehavior)
    workspace: WorkspaceBehavior = Field(default_factory=WorkspaceBehavior)
    git: GitBehavior = Field(default_factory=GitBehavior)


class WorkflowFile(BaseModel):
    workflow: WorkflowConfig


class Settings(BaseModel):
    root: Path
    config_dir: Path
    workspace_root: Path
    models: ModelsConfig
    autonomy: AutonomyConfig
    workflow: WorkflowConfig

    model_config = {"arbitrary_types_allowed": True}
