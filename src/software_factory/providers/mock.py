"""Scripted provider used by tests and offline demonstrations.

The mock provider never contacts a network. Each process loads ``script_path``
from disk, so a new process starts at the beginning of the script. In-memory
``responses`` persist only for the life of the instance. Real providers do not
have this limitation.
"""

from __future__ import annotations

import json
from pathlib import Path

from software_factory.exceptions import ProviderError
from software_factory.providers.base import ChatMessage, LLMProvider, LLMResponse


class MockProvider(LLMProvider):
    provider_name = "mock"

    def __init__(
        self,
        *,
        model: str,
        temperature: float = 0,
        max_output_tokens: int = 1024,
        timeout: float = 30,
        responses: list[str] | None = None,
        script_path: str | None = None,
    ) -> None:
        super().__init__(
            model=model,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout=timeout,
        )
        self.script_path = script_path
        self.responses = list(responses or [])
        if script_path:
            path = Path(script_path)
            if not path.is_file():
                raise ProviderError(f"Mock provider script does not exist: {path}")
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(loaded, list) or not all(isinstance(item, str) for item in loaded):
                raise ProviderError(f"Mock provider script must be a JSON list of strings: {path}")
            if not loaded:
                raise ProviderError(f"Mock provider script is empty: {path}")
            self.responses = loaded
        self.calls: list[list[ChatMessage]] = []

    def validate_ready(self) -> None:
        if not self.responses and not self.script_path:
            raise ProviderError(
                f"Mock provider '{self.model}' has no scripted responses. "
                "Set script_path in the model configuration or pass responses in memory."
            )

    async def generate(self, messages: list[ChatMessage], **kwargs: object) -> LLMResponse:
        self.calls.append(list(messages))
        if not self.responses:
            raise ProviderError(f"Mock provider '{self.model}' has no scripted responses left")
        content = self.responses.pop(0)
        return LLMResponse(content=content, provider=self.provider_name, model=self.model)
