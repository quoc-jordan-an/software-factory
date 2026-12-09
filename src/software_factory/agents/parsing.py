"""Parse the JSON protocol shared by every agent."""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from software_factory.exceptions import AgentError


class ToolCall(BaseModel):
    name: str
    arguments: dict = Field(default_factory=dict)

    @field_validator("arguments", mode="before")
    @classmethod
    def arguments_must_be_object(cls, value: object) -> object:
        if value is None:
            return {}
        if isinstance(value, str):
            loaded = json.loads(value)
            if not isinstance(loaded, dict):
                raise ValueError("tool arguments must be a JSON object")
            return loaded
        return value


class AgentAction(BaseModel):
    action: Literal["tool", "final"]
    calls: list[ToolCall] = Field(default_factory=list)
    output: dict | None = None


def extract_json(text: str) -> object:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start >= 0 and end > start:
            return json.loads(stripped[start : end + 1])
        raise


def parse_agent_action(text: str, output_model: type[BaseModel]) -> AgentAction:
    try:
        data = extract_json(text)
    except json.JSONDecodeError as exc:
        raise AgentError(f"response was not valid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise AgentError("response JSON must be an object")
    if "action" not in data:
        try:
            validated = output_model.model_validate(data)
        except ValidationError as exc:
            raise AgentError(f"response did not match the required output: {exc}") from exc
        return AgentAction(action="final", output=validated.model_dump())
    try:
        action = AgentAction.model_validate(data)
    except ValidationError as exc:
        raise AgentError(f"response did not match the agent protocol: {exc}") from exc
    if action.action == "tool" and not action.calls:
        raise AgentError("a tool action needs at least one call")
    if action.action == "final":
        if action.output is None:
            raise AgentError("a final action needs an output object")
        try:
            output_model.model_validate(action.output)
        except ValidationError as exc:
            raise AgentError(f"final output did not match the required schema: {exc}") from exc
    return action
