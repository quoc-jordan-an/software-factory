import json
from pathlib import Path

from typer.testing import CliRunner

from software_factory.cli.main import app
from tests.conftest import init_repo
from tests.test_workflow import _happy_scripts

runner = CliRunner()


def test_config_and_version_commands():
    config = runner.invoke(app, ["config"])
    assert config.exit_code == 0
    assert "Autonomy: supervised" in config.stdout
    assert "planner:" in config.stdout
    assert "sk-" not in config.stdout
    version = runner.invoke(app, ["version"])
    assert version.exit_code == 0
    assert version.stdout.strip()


def test_status_approve_and_run_through_the_cli(tmp_path: Path):
    config_dir = tmp_path / "config"
    workspace = tmp_path / "workspaces"
    config_dir.mkdir()
    _write_mock_config(config_dir, _happy_scripts())
    source = init_repo(tmp_path / "source")
    empty = runner.invoke(app, ["status", "--workspace", str(workspace), "--config-dir", str(config_dir)])
    assert empty.exit_code == 0
    assert "No tasks" in empty.stdout

    completed = runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(source),
            "--task",
            "Add answer() that returns 1 and a unit test.",
            "--config-dir",
            str(config_dir),
            "--workspace",
            str(workspace),
            "--task-id",
            "task-cli",
        ],
    )
    assert completed.exit_code == 0, completed.stdout + completed.stderr
    assert "task-cli" in completed.stdout
    assert "Tests passed: True" in completed.stdout
    assert "Review: APPROVED" in completed.stdout

    inspected = runner.invoke(
        app,
        ["inspect", "task-cli", "--workspace", str(workspace), "--config-dir", str(config_dir)],
    )
    assert inspected.exit_code == 0
    assert "tests_executed" in inspected.stdout or "Tests passed" in inspected.stdout

    diff = runner.invoke(
        app,
        ["diff", "task-cli", "--workspace", str(workspace), "--config-dir", str(config_dir)],
    )
    assert diff.exit_code == 0
    assert "app.py" in diff.stdout

    missing = runner.invoke(
        app,
        ["approve", "task-cli", "--workspace", str(workspace), "--config-dir", str(config_dir)],
    )
    assert missing.exit_code == 1
    assert "no pending approval" in missing.stdout.lower() or "no pending approval" in missing.stderr.lower()


def test_run_reports_provider_configuration_errors(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    role = "provider: openai\nmodel: gpt-test\ntemperature: 0\nmax_output_tokens: 32\n"
    indented = "\n".join("    " + line for line in role.splitlines())
    models = "models:\n" + "\n".join(f"  {name}:\n{indented}" for name in ("planner", "developer", "tester", "reviewer"))
    (config_dir / "models.yaml").write_text(models, encoding="utf-8")
    (config_dir / "autonomy.yaml").write_text(
        Path("config/autonomy.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (config_dir / "workflow.yaml").write_text("workflow:\n  max_iterations: 1\n", encoding="utf-8")
    result = runner.invoke(
        app,
        ["run", "--repo", str(tmp_path), "--task", "noop", "--config-dir", str(config_dir)],
    )
    assert result.exit_code == 1
    assert "OPENAI_API_KEY" in result.stderr


def _write_mock_config(config_dir: Path, scripts: dict[str, list[str]]) -> None:
    roles = []
    for name, responses in scripts.items():
        script = config_dir / f"{name}.json"
        script.write_text(json.dumps(responses), encoding="utf-8")
        roles.append(
            f"  {name}:\n"
            f"    provider: mock\n"
            f"    model: {name}\n"
            f"    temperature: 0\n"
            f"    max_output_tokens: 1024\n"
            f"    script_path: {script}\n"
        )
    (config_dir / "models.yaml").write_text("models:\n" + "\n".join(roles), encoding="utf-8")
    (config_dir / "autonomy.yaml").write_text(
        Path("config/autonomy.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (config_dir / "workflow.yaml").write_text(
        Path("config/workflow.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
