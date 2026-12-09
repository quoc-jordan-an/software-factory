"""Google Gemini generateContent provider."""

from __future__ import annotations

from urllib.parse import quote

import httpx

from software_factory.exceptions import ProviderError
from software_factory.providers.base import ChatMessage, HealthStatus, LLMProvider, LLMResponse
from software_factory.providers.http import format_http_error

_DEFAULT_BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiProvider(LLMProvider):
    provider_name = "gemini"

    def __init__(
        self,
        *,
        model: str,
        temperature: float,
        max_output_tokens: int,
        timeout: float,
        api_key: str,
        base_url: str = _DEFAULT_BASE,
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
                "Gemini is selected but no API key is set. "
                "Export GEMINI_API_KEY or GOOGLE_API_KEY, or set api_key_env."
            )

    async def generate(self, messages: list[ChatMessage], **kwargs: object) -> LLMResponse:
        self.validate_ready()
        system_parts, contents = _to_gemini(messages)
        payload: dict = {
            "contents": contents,
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": self.max_output_tokens,
            },
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        url = f"{self.base_url}/models/{quote(self.model, safe='')}:generateContent"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
                response = await client.post(
                    url,
                    headers={"x-goog-api-key": self.api_key},
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise ProviderError(f"Gemini request failed: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise ProviderError(f"Gemini request failed: {format_http_error(response)}")
        return LLMResponse(content=_message_text(response), provider=self.provider_name, model=self.model)

    async def healthcheck(self) -> HealthStatus:
        try:
            self.validate_ready()
        except ProviderError as exc:
            return HealthStatus(ok=False, detail=str(exc))
        url = f"{self.base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=min(self.timeout, 10), transport=self._transport) as client:
                response = await client.get(url, headers={"x-goog-api-key": self.api_key})
        except httpx.HTTPError as exc:
            return HealthStatus(ok=False, detail=f"unreachable: {exc.__class__.__name__}")
        if response.status_code >= 400:
            return HealthStatus(ok=False, detail=format_http_error(response))
        return HealthStatus(ok=True, detail="reachable")


def _to_gemini(messages: list[ChatMessage]) -> tuple[list[str], list[dict]]:
    system_parts: list[str] = []
    contents: list[dict] = []
    for message in messages:
        if message.role == "system":
            system_parts.append(message.content)
            continue
        role = "user" if message.role == "user" else "model"
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += "\n\n" + message.content
        else:
            contents.append({"role": role, "parts": [{"text": message.content}]})
    if not contents:
        contents.append({"role": "user", "parts": [{"text": ""}]})
    if contents[0]["role"] != "user":
        contents.insert(0, {"role": "user", "parts": [{"text": "(continue)"}]})
    return system_parts, contents


def _message_text(response: httpx.Response) -> str:
    try:
        data = response.json()
        parts = data["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ProviderError("Gemini returned an unexpected response") from exc
    text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    if not text.strip():
        raise ProviderError("Gemini returned an empty response")
    return text
