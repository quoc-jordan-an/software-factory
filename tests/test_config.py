import textwrap
from pathlib import Path

import pytest

from software_factory.config.loader import collect_startup_errors, load_settings
from software_factory.exceptions import ConfigError
from software_factory.paths import factory_root


def test_shipped_configuration_uses_grok_for_every_role():
    settings = load_settings()
    for role in ("planner", "developer", "tester", "reviewer"):
        spec = settings.models.for_role(role)
        assert spec.provider == "openai"
        assert spec.model == "grok-4.7"
        assert spec.base_url == "https://api.x.ai/v1"
        assert spec.api_key_env == "XAI_API_KEY"
    assert settings.autonomy.level == "supervised"
    assert settings.autonomy.permissions.merge_to_main is False
    assert settings.autonomy.permissions.deploy_to_production is False
    assert settings.root == factory_root()


def test_unknown_provider_is_rejected(tmp_path: Path):
    _write_configs(tmp_path, provider="not-a-provider")
    with pytest.raises(ConfigError) as caught:
        load_settings(tmp_path)
    assert "unknown provider" in str(caught.value)


def test_temperature_and_empty_model_are_rejected(tmp_path: Path):
    _write_configs(tmp_path, temperature="9", model="")
    with pytest.raises(ConfigError) as caught:
        load_settings(tmp_path)
    message = str(caught.value)
    assert "temperature" in message
    assert "model" in message


def test_missing_file(tmp_path: Path):
    with pytest.raises(ConfigError) as caught:
        load_settings(tmp_path)
    assert "Missing configuration file" in str(caught.value)


def test_missing_openai_key_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    _write_configs(tmp_path, provider="openai", model="gpt-test")
    settings = load_settings(tmp_path)
    errors = collect_startup_errors(settings, live=False)
    assert any("OPENAI_API_KEY" in error for error in errors)


def test_autonomy_aliases(tmp_path: Path):
    _write_configs(tmp_path, level="fully autonomous")
    settings = load_settings(tmp_path)
    assert settings.autonomy.level == "fully-autonomous"


def _write_configs(directory: Path, **overrides: str) -> None:
    provider = overrides.get("provider", "mock")
    model = overrides.get("model", "scripted")
    temperature = overrides.get("temperature", "0")
    level = overrides.get("level", "supervised")
    role = textwrap.dedent(
        f"""
        provider: {provider}
        model: "{model}"
        temperature: {temperature}
        max_output_tokens: 128
        script_path: "{directory / "script.json"}"
        """
    )
    (directory / "script.json").write_text('["{}"]', encoding="utf-8")
    (directory / "models.yaml").write_text(
        "models:\n" + "\n".join(f"  {name}:\n{textwrap.indent(role, '    ')}" for name in ("planner", "developer", "tester", "reviewer")),
        encoding="utf-8",
    )
    (directory / "autonomy.yaml").write_text(
        textwrap.dedent(
            f"""
            autonomy:
              level: {level}
              permissions:
                read_files: true
                modify_files: true
                run_commands: true
                run_tests: true
                create_branches: true
                commit_changes: true
                push_branches: true
                create_pull_requests: true
                merge_to_main: false
                deploy_to_production: false
              requirements:
                tests_must_pass: true
                reviewer_must_approve: true
                max_iterations: 3
                require_human_approval_before_merge: true
                require_human_approval_before_deploy: true
            """
        ),
        encoding="utf-8",
    )
    (directory / "workflow.yaml").write_text("workflow:\n  max_iterations: 2\n", encoding="utf-8")
