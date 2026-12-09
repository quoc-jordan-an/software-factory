"""Tool results and the registry agents call."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from software_factory.exceptions import PermissionDenied, ToolError
from software_factory.logging_utils import TaskLogger


class ToolSpec(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    name: str
    ok: bool
    output: str = ""
    error: str | None = None
    exit_code: int | None = None


class ToolRegistry:
    def __init__(self, logger: TaskLogger | None = None) -> None:
        self.logger = logger
        self._tools: dict[str, tuple[ToolSpec, Callable[[dict], ToolResult]]] = {}

    def register(self, spec: ToolSpec, function: Callable[[dict], ToolResult]) -> None:
        self._tools[spec.name] = (spec, function)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def definitions(self) -> list[dict[str, Any]]:
        return [spec.model_dump() for spec, _function in self._tools.values()]

    def execute(self, name: str, arguments: dict | None) -> ToolResult:
        arguments = arguments or {}
        self._log("tool_call", name, summarize_arguments(arguments))
        if name not in self._tools:
            result = ToolResult(name=name, ok=False, error=f"unknown tool '{name}'")
            self._log("tool_result", name, {"ok": False, "error": result.error})
            return result
        try:
            result = self._tools[name][1](arguments)
        except PermissionDenied as exc:
            result = ToolResult(name=name, ok=False, error=str(exc))
        except ToolError as exc:
            result = ToolResult(name=name, ok=False, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - tools must not crash the agent loop
            result = ToolResult(name=name, ok=False, error=f"{exc.__class__.__name__}: {exc}")
        self._log(
            "tool_result",
            name,
            {"ok": result.ok, "exit_code": result.exit_code, "error": result.error},
        )
        return result

    def _log(self, event: str, name: str, detail: dict) -> None:
        if self.logger is None:
            return
        self.logger.event(event=event, tool=name, detail=detail)


def summarize_arguments(arguments: dict) -> dict:
    summary: dict[str, Any] = {}
    for key, value in arguments.items():
        if key in {"content", "old", "new"} and isinstance(value, str):
            summary[key] = f"<{len(value)} characters>"
        else:
            summary[key] = value
    return summary
