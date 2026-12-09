"""Small shared helpers."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from software_factory.exceptions import ConfigError

_TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_task_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"task-{stamp}-{uuid.uuid4().hex[:6]}"


def validate_task_id(task_id: str) -> str:
    if not _TASK_ID.fullmatch(task_id or ""):
        raise ConfigError(
            "Task id must start with a letter or number and contain only letters, "
            "numbers, dots, underscores, and hyphens."
        )
    return task_id


def clip(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    omitted = len(text) - limit
    return text[:limit] + f"\n...[truncated {omitted} characters]"
