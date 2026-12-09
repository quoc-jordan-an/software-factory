"""Developer agent. File changes happen only through workspace tools."""

from __future__ import annotations

from software_factory.agents.runner import AgentRunner
from software_factory.agents.schemas import DeveloperReport
from software_factory.logging_utils import TaskLogger
from software_factory.providers.base import LLMProvider
from software_factory.tools.base import ToolRegistry


class DeveloperAgent:
    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        system_prompt: str,
        max_turns: int,
        logger: TaskLogger | None,
    ) -> None:
        self.runner = AgentRunner(
            provider=provider,
            registry=registry,
            system_prompt=system_prompt,
            max_turns=max_turns,
            logger=logger,
            agent_name="developer",
        )

    async def implement(self, user_content: str) -> DeveloperReport:
        return await self.runner.run(user_content, DeveloperReport)
