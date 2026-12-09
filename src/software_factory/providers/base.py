"""Provider interface shared by every model backend."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel, Field

# Mutated by ``register_provider`` so configuration can accept extensions
# without editing each call site.
KNOWN_PROVIDERS: set[str] = {"openai", "gemini", "ollama", "mock"}


class ChatMessage(BaseModel):
    role: str = Field(pattern="^(system|user|assistant)$")
    content: str


class LLMResponse(BaseModel):
    content: str
    provider: str
    model: str


class HealthStatus(BaseModel):
    ok: bool
    detail: str


class LLMProvider(ABC):
    """Async text generation used by every agent.

    Implementations must not log API keys. ``generate`` receives ordinary chat
    messages and returns the assistant text. Tool calling is handled above this
    layer so local and hosted models share one protocol.
    """

    provider_name: str

    def __init__(
        self,
        *,
        model: str,
        temperature: float,
        max_output_tokens: int,
        timeout: float,
    ) -> None:
        self.model = model
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.timeout = timeout

    @abstractmethod
    async def generate(self, messages: list[ChatMessage], **kwargs: object) -> LLMResponse:
        """Return the assistant message for ``messages``."""

    def validate_ready(self) -> None:
        """Raise ``ProviderError`` when the provider cannot be used."""

    async def healthcheck(self) -> HealthStatus:
        try:
            self.validate_ready()
        except Exception as exc:  # noqa: BLE001 - health checks report every failure
            return HealthStatus(ok=False, detail=str(exc))
        return HealthStatus(ok=True, detail="configured")


def register_provider(name: str) -> None:
    if not name or not name.strip():
        raise ValueError("provider name is required")
    KNOWN_PROVIDERS.add(name.strip())
