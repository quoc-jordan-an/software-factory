"""Load and validate YAML configuration."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import ValidationError

from software_factory.config.schema import (
    ROLES,
    AutonomyFile,
    ModelsFile,
    Settings,
    WorkflowFile,
)
from software_factory.exceptions import ConfigError, ProviderError
from software_factory.paths import factory_root


def load_settings(config_dir: Path | None = None, root: Path | None = None) -> Settings:
    factory = (root or factory_root()).resolve()
    directory = (Path(config_dir) if config_dir else factory / "config").resolve()
    models = _load_model(directory / "models.yaml", ModelsFile, "models.yaml")
    autonomy = _load_model(directory / "autonomy.yaml", AutonomyFile, "autonomy.yaml")
    workflow_file = _load_model(directory / "workflow.yaml", WorkflowFile, "workflow.yaml")
    workspace = Path(workflow_file.workflow.workspace.root)
    if not workspace.is_absolute():
        workspace = factory / workspace
    return Settings(
        root=factory,
        config_dir=directory,
        workspace_root=workspace.resolve(),
        models=models.models,
        autonomy=autonomy.autonomy,
        workflow=workflow_file.workflow,
    )


def apply_workspace_override(settings: Settings, workspace: Path | None) -> Settings:
    selected = workspace
    if selected is None and os.environ.get("SOFTWARE_FACTORY_WORKSPACE"):
        selected = Path(os.environ["SOFTWARE_FACTORY_WORKSPACE"])
    if selected is None:
        return settings
    path = Path(selected).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    return settings.model_copy(update={"workspace_root": path})


def collect_startup_errors(settings: Settings, *, live: bool = True) -> list[str]:
    """Return human-readable reasons the configured providers cannot run.

    Cloud providers are checked for credentials only. Ollama is contacted when
    ``live`` is true because a missing local server is the usual failure.
    """

    from software_factory.providers.factory import ProviderFactory

    factory = ProviderFactory(settings)
    errors: list[str] = []
    for role in ROLES:
        spec = settings.models.for_role(role)
        try:
            provider = factory.for_role(role)
        except (ConfigError, ProviderError) as exc:
            errors.append(f"{role}: {exc}")
            continue
        if spec.provider == "ollama" and not live:
            continue
        try:
            provider.validate_ready()
        except (ConfigError, ProviderError) as exc:
            errors.append(f"{role}: {exc}")
    return errors


def _load_model(path: Path, model: type, label: str):
    data = _read_yaml(path, label)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_validation(label, exc)) from exc


def _read_yaml(path: Path, label: str) -> dict:
    if not path.is_file():
        raise ConfigError(f"Missing configuration file: {path}")
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Could not parse {label}: {exc}") from exc
    if loaded is None:
        raise ConfigError(f"{label} is empty")
    if not isinstance(loaded, dict):
        raise ConfigError(f"{label} must be a mapping")
    return loaded


def _format_validation(label: str, exc: ValidationError) -> str:
    lines = [f"Invalid configuration in {label}:"]
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or label
        lines.append(f"  - {location}: {error['msg']}")
    return "\n".join(lines)
