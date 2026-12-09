"""Tool loop shared by the specialized agents."""

from __future__ import annotations

import json

from pydantic import BaseModel, ValidationError

from software_factory.agents.parsing import parse_agent_action
from software_factory.exceptions import AgentError, ProviderError
from software_factory.logging_utils import TaskLogger
from software_factory.providers.base import ChatMessage, LLMProvider
from software_factory.tools.base import ToolRegistry, ToolResult


class AgentRunner:
    def __init__(
        self,
        *,
        provider: LLMProvider,
        registry: ToolRegistry,
        system_prompt: str,
        max_turns: int,
        logger: TaskLogger | None,
        agent_name: str,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.system_prompt = system_prompt
        self.max_turns = max_turns
        self.logger = logger
        self.agent_name = agent_name

    async def run(self, user_content: str, output_model: type[BaseModel]) -> BaseModel:
        messages = [
            ChatMessage(role="system", content=self.system_prompt),
            ChatMessage(role="user", content=user_content),
        ]
        last_error = "the model did not respond"
        for turn in range(1, self.max_turns + 1):
            self._event("llm_request", turn=turn, provider=self.provider.provider_name, model=self.provider.model)
            try:
                response = await self.provider.generate(messages)
            except ProviderError:
                raise
            except Exception as exc:  # noqa: BLE001 - surface provider bugs as provider failures
                raise ProviderError(f"{self.agent_name} provider failed: {exc}") from exc
            messages.append(ChatMessage(role="assistant", content=response.content))
            try:
                action = parse_agent_action(response.content, output_model)
            except (AgentError, ValidationError, ValueError) as exc:
                last_error = str(exc)
                messages.append(ChatMessage(role="user", content=_repair(last_error)))
                continue
            if action.action == "final":
                assert action.output is not None
                return output_model.model_validate(action.output)
            results: list[ToolResult] = []
            for call in action.calls:
                results.append(self.registry.execute(call.name, call.arguments))
            messages.append(ChatMessage(role="user", content=_format_results(results)))
        raise AgentError(f"{self.agent_name} stopped after {self.max_turns} turns: {last_error}")

    def _event(self, event: str, **fields: object) -> None:
        if self.logger is None:
            return
        self.logger.event(event=event, agent=self.agent_name, **fields)


def _repair(error: str) -> str:
    return (
        "The previous response was not usable. Reply with one JSON object and no markdown. "
        "Use {\"action\":\"tool\",\"calls\":[{\"name\":\"tool_name\",\"arguments\":{}}]} "
        "or {\"action\":\"final\",\"output\":{...}}. "
        f"Error: {error}"
    )


def _format_results(results: list[ToolResult]) -> str:
    payload = [result.model_dump() for result in results]
    return "Tool results:\n" + json.dumps(payload, indent=2)
