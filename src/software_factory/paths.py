"""Locate the factory installation and its configuration files."""

from __future__ import annotations

import os
from pathlib import Path

from software_factory.exceptions import ConfigError


def factory_root() -> Path:
    """Return the repository that contains ``config/`` and ``prompts/``.

    ``SOFTWARE_FACTORY_HOME`` wins. Otherwise the search starts at the current
    directory and at this file, so an editable install and a direct checkout
    both work.
    """

    override = os.environ.get("SOFTWARE_FACTORY_HOME")
    if override:
        root = Path(override).expanduser().resolve()
        _require_layout(root)
        return root

    here = Path(__file__).resolve()
    candidates = [Path.cwd(), *here.parents]
    for candidate in candidates:
        if (candidate / "config" / "models.yaml").is_file() and (
            candidate / "prompts" / "planner.md"
        ).is_file():
            return candidate.resolve()
    raise ConfigError(
        "Could not locate the software factory root. Set SOFTWARE_FACTORY_HOME "
        "to the directory that contains config/ and prompts/."
    )


def _require_layout(root: Path) -> None:
    if not (root / "config" / "models.yaml").is_file():
        raise ConfigError(f"SOFTWARE_FACTORY_HOME does not contain config/models.yaml: {root}")
    if not (root / "prompts" / "planner.md").is_file():
        raise ConfigError(f"SOFTWARE_FACTORY_HOME does not contain prompts/planner.md: {root}")
