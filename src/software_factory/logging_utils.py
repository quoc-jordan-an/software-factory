"""Structured logs that never keep credentials."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from software_factory.util import utcnow

_SECRET_KEY = re.compile(r"(key|token|secret|password|credential|authorization|passwd)", re.I)
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{6,}"), "[redacted]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{6,}"), "Bearer [redacted]"),
    (re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*([:=])\s*\S+"), r"\1\2 [redacted]"),
    (re.compile(r"https?://[^/\s:@]+:[^/\s@]+@"), "https://[redacted]@"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{10,}"), "[redacted]"),
]


def redact(text: str) -> str:
    redacted = text
    for pattern, replacement in _PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def sanitize(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if _SECRET_KEY.search(str(key)):
                cleaned[str(key)] = "[redacted]"
                continue
            cleaned[str(key)] = sanitize(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [sanitize(item) for item in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact(str(value))


def configure_logging(level: str = "INFO") -> None:
    if getattr(configure_logging, "_configured", False):
        return
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    configure_logging._configured = True  # type: ignore[attr-defined]


class TaskLogger:
    """Append-only JSONL log stored beside a task workspace."""

    def __init__(self) -> None:
        self.task_id: str | None = None
        self.path: Path | None = None
        self._logger = logging.getLogger("software_factory")

    def bind(self, task_id: str, task_dir: Path) -> None:
        self.task_id = task_id
        self.path = Path(task_dir) / "events.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def event(self, **fields: Any) -> None:
        record = sanitize({"ts": utcnow(), "task_id": self.task_id, **fields})
        self._logger.info("%s %s", record.get("event", "event"), record.get("stage", ""))
        if self.path is None:
            return
        try:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, default=str) + "\n")
        except OSError as exc:
            self._logger.warning("could not write task log: %s", exc.__class__.__name__)
