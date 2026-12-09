"""Load factory prompts and attach the target project's AGENTS.md.

The orchestration code does this explicitly. A target repository's AGENTS.md
does not load factory prompts, and factory prompts do not replace it.
"""

from __future__ import annotations

import json
from pathlib import Path

from software_factory.exceptions import ConfigError
from software_factory.tools.base import ToolRegistry
from software_factory.util import clip


def load_prompt(root: Path, name: str) -> str:
    path = Path(root) / "prompts" / f"{name}.md"
    if not path.is_file():
        raise ConfigError(f"Missing prompt file: {path}")
    return path.read_text(encoding="utf-8")


def build_system_prompt(agent_prompt: str, project_instructions: str, registry: ToolRegistry | None) -> str:
    instructions = (project_instructions or "").strip()
    if instructions:
        project = (
            "Target project instructions from AGENTS.md follow. "
            "Honor them when they do not conflict with the factory safety rules in this prompt. "
            "Factory safety rules win.\n\n" + clip(instructions, 12_000)
        )
    else:
        project = "The target project did not provide an AGENTS.md file."
    if registry is None or not registry.definitions():
        catalog = "No tools are available in this step."
    else:
        catalog = "Available tools:\n" + json.dumps(registry.definitions(), indent=2)
    return agent_prompt.strip() + "\n\n---\n\n" + project + "\n\n---\n\n" + catalog
