"""OpenAI chat completions provider."""

from __future__ import annotations

import httpx

from software_factory.exceptions import ProviderError
from software_factory.providers.base import ChatMessage, HealthStatus, LLMProvider, LLMResponse
from software_factory.providers.http import format_http_error


class OpenAIProvider(LLMProvider):
    provider_name = "openai"

    def __init__(
        self,
        *,
        model: str,
        temperature: float,
        max_output_tokens: int,
        timeout: float,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            model=model,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout=timeout,
        )
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._transport = transport

    def validate_ready(self) -> None:
        if not self.api_key:
            raise ProviderError(
                "OpenAI is selected but no API key is set. "
                "Export OPENAI_API_KEY or set api_key_env in the model configuration."
            )

    async def generate(self, messages: list[ChatMessage], **kwargs: object) -> LLMResponse:
        self.validate_ready()
        payload = {
            "model": self.model,
            "messages": [message.model_dump() for message in messages],
            "temperature": self.temperature,
            "max_tokens": self.max_output_tokens,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise ProviderError(f"OpenAI request failed: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise ProviderError(f"OpenAI request failed: {format_http_error(response)}")
        content = _message_text(response)
        return LLMResponse(content=content, provider=self.provider_name, model=self.model)

    async def healthcheck(self) -> HealthStatus:
        try:
            self.validate_ready()
        except ProviderError as exc:
            return HealthStatus(ok=False, detail=str(exc))
        try:
            async with httpx.AsyncClient(timeout=min(self.timeout, 10), transport=self._transport) as client:
                response = await client.get(
                    f"{self.base_url}/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
        except httpx.HTTPError as exc:
            return HealthStatus(ok=False, detail=f"unreachable: {exc.__class__.__name__}")
        if response.status_code >= 400:
            return HealthStatus(ok=False, detail=format_http_error(response))
        return HealthStatus(ok=True, detail="reachable")


def _message_text(response: httpx.Response) -> str:
    try:
        data = response.json()
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ProviderError("OpenAI returned an unexpected response") from exc
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    if not isinstance(content, str) or not content.strip():
        raise ProviderError("OpenAI returned an empty response")
    return content
