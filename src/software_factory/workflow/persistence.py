"""JSON persistence for task state."""

from __future__ import annotations

import json
from pathlib import Path

from software_factory.exceptions import WorkspaceError
from software_factory.util import validate_task_id


class StateStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def directory(self, task_id: str) -> Path:
        validate_task_id(task_id)
        path = (self.root / task_id).resolve()
        if path.parent != self.root:
            raise WorkspaceError("task path escapes the workspace root")
        return path

    def save(self, state: dict) -> Path:
        directory = self.directory(state["task_id"])
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / "state.json"
        temporary = directory / "state.json.tmp"
        temporary.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        temporary.replace(target)
        return target

    def load(self, task_id: str) -> dict:
        path = self.directory(task_id) / "state.json"
        if not path.is_file():
            raise WorkspaceError(f"No saved task named {task_id}.")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise WorkspaceError(f"Saved state for {task_id} is unreadable.") from exc

    def list_tasks(self) -> list[dict]:
        if not self.root.exists():
            return []
        tasks: list[dict] = []
        for child in sorted(self.root.iterdir()):
            state_path = child / "state.json"
            if not state_path.is_file():
                continue
            try:
                tasks.append(json.loads(state_path.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                continue
        return tasks
