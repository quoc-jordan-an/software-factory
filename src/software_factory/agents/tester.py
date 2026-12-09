"""Tester agent. It explains command results; it does not invent them."""

from __future__ import annotations

from software_factory.agents.runner import AgentRunner
from software_factory.agents.schemas import TestReport
from software_factory.logging_utils import TaskLogger
from software_factory.providers.base import LLMProvider
from software_factory.tools.base import ToolRegistry


class TesterAgent:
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
            agent_name="tester",
        )

    async def analyze(self, user_content: str) -> TestReport:
        return await self.runner.run(user_content, TestReport)
