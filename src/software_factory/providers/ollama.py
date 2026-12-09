"""Ollama chat provider for locally hosted models."""

from __future__ import annotations

import httpx

from software_factory.exceptions import ProviderError
from software_factory.providers.base import ChatMessage, HealthStatus, LLMProvider, LLMResponse
from software_factory.providers.http import format_http_error


class OllamaProvider(LLMProvider):
    provider_name = "ollama"

    def __init__(
        self,
        *,
        model: str,
        temperature: float,
        max_output_tokens: int,
        timeout: float,
        base_url: str = "http://127.0.0.1:11434",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            model=model,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout=timeout,
        )
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._validated = False

    def validate_ready(self) -> None:
        if self._validated:
            return
        ok, detail = ollama_status(
            self.base_url,
            self.model,
            timeout=min(self.timeout, 3),
            transport=self._transport,
        )
        if not ok:
            raise ProviderError(detail)
        self._validated = True

    async def generate(self, messages: list[ChatMessage], **kwargs: object) -> LLMResponse:
        self.validate_ready()
        payload = {
            "model": self.model,
            "messages": [message.model_dump() for message in messages],
            "stream": False,
            "options": {
                "temperature": self.temperature,
                "num_predict": self.max_output_tokens,
            },
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
                response = await client.post(f"{self.base_url}/api/chat", json=payload)
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Ollama request failed: {exc.__class__.__name__}. "
                f"Is `ollama serve` running at {self.base_url}?"
            ) from exc
        if response.status_code >= 400:
            raise ProviderError(f"Ollama request failed: {format_http_error(response)}")
        try:
            content = response.json()["message"]["content"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("Ollama returned an unexpected response") from exc
        if not isinstance(content, str) or not content.strip():
            raise ProviderError("Ollama returned an empty response")
        return LLMResponse(content=content, provider=self.provider_name, model=self.model)

    async def healthcheck(self) -> HealthStatus:
        ok, detail = ollama_status(
            self.base_url,
            self.model,
            timeout=min(self.timeout, 3),
            transport=self._transport,
        )
        return HealthStatus(ok=ok, detail=detail)


def ollama_status(
    base_url: str,
    model: str,
    timeout: float = 3,
    transport: httpx.BaseTransport | None = None,
) -> tuple[bool, str]:
    url = base_url.rstrip("/") + "/api/tags"
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            response = client.get(url)
    except httpx.HTTPError as exc:
        return False, (
            f"Ollama is not reachable at {base_url} ({exc.__class__.__name__}). "
            "Start it with `ollama serve`, or change the provider in config/models.yaml."
        )
    if response.status_code != 200:
        return False, f"Ollama at {base_url} returned {format_http_error(response)}"
    try:
        names = [item.get("name", "") for item in response.json().get("models", [])]
    except ValueError:
        return False, f"Ollama at {base_url} returned a response that was not JSON"
    available = ", ".join(name for name in names if name) or "(none)"
    if model not in names and f"{model}:latest" not in names:
        return False, (
            f"Ollama is reachable at {base_url} but model '{model}' is not pulled. "
            f"Available models: {available}. "
            f"Pull it with `ollama pull {model}` or choose another model in config/models.yaml."
        )
    return True, "reachable"
