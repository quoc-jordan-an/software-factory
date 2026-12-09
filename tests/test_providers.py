import asyncio

import httpx
import pytest

from software_factory.config.schema import ModelRoleConfig, ModelsConfig
from software_factory.exceptions import ProviderError
from software_factory.providers.base import ChatMessage
from software_factory.providers.factory import ProviderFactory, create_provider
from software_factory.providers.gemini import GeminiProvider
from software_factory.providers.mock import MockProvider
from software_factory.providers.ollama import OllamaProvider
from software_factory.providers.openai import OpenAIProvider


def test_hybrid_factory_selects_each_provider(settings, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-value")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-value")
    settings = settings.model_copy(
        update={
            "models": ModelsConfig(
                planner=ModelRoleConfig(provider="gemini", model="gemini-test"),
                developer=ModelRoleConfig(provider="ollama", model="local-test", base_url="http://127.0.0.1:11434"),
                tester=ModelRoleConfig(provider="ollama", model="local-test", base_url="http://127.0.0.1:11434"),
                reviewer=ModelRoleConfig(provider="openai", model="gpt-test"),
            )
        }
    )
    factory = ProviderFactory(settings)
    assert isinstance(factory.for_role("planner"), GeminiProvider)
    assert isinstance(factory.for_role("developer"), OllamaProvider)
    assert isinstance(factory.for_role("tester"), OllamaProvider)
    assert isinstance(factory.for_role("reviewer"), OpenAIProvider)
    assert factory.for_role("developer") is factory.for_role("developer")


def test_openai_generate_and_redacts_errors():
    secret = "sk-test-secret"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {secret}"
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(401, text=f"bad key {secret}")
        return httpx.Response(200, json={"data": []})

    provider = OpenAIProvider(
        model="gpt-test",
        temperature=0,
        max_output_tokens=16,
        timeout=5,
        api_key=secret,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ProviderError) as caught:
        asyncio.run(provider.generate([ChatMessage(role="user", content="hi")]))
    assert secret not in str(caught.value)
    assert "401" in str(caught.value)


def test_openai_reads_message_text():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})

    provider = OpenAIProvider(
        model="gpt-test",
        temperature=0,
        max_output_tokens=16,
        timeout=5,
        api_key="sk-test-secret",
        transport=httpx.MockTransport(handler),
    )
    response = asyncio.run(provider.generate([ChatMessage(role="user", content="hi")]))
    assert response.content == "hello"
    assert response.provider == "openai"


def test_gemini_maps_roles_and_does_not_put_the_key_in_the_url():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["header"] = request.headers.get("x-goog-api-key")
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "planned"}]}}]},
        )

    provider = GeminiProvider(
        model="gemini-test",
        temperature=0.2,
        max_output_tokens=32,
        timeout=5,
        api_key="AIzaSecretValue123456",
        transport=httpx.MockTransport(handler),
    )
    response = asyncio.run(
        provider.generate(
            [
                ChatMessage(role="system", content="rules"),
                ChatMessage(role="user", content="task"),
            ]
        )
    )
    assert response.content == "planned"
    assert "AIzaSecretValue123456" not in seen["url"]
    assert seen["header"] == "AIzaSecretValue123456"


def test_ollama_reports_a_missing_model():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "other:latest"}]})
        return httpx.Response(200, json={"message": {"content": "unused"}})

    provider = OllamaProvider(
        model="qwen-test",
        temperature=0,
        max_output_tokens=16,
        timeout=5,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ProviderError) as caught:
        provider.validate_ready()
    assert "qwen-test" in str(caught.value)
    assert "not pulled" in str(caught.value)


def test_ollama_generate_uses_chat_api():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "demo:latest"}]})
        assert request.url.path == "/api/chat"
        return httpx.Response(200, json={"message": {"content": "{\"ok\": true}"}})

    provider = OllamaProvider(
        model="demo",
        temperature=0,
        max_output_tokens=16,
        timeout=5,
        transport=httpx.MockTransport(handler),
    )
    response = asyncio.run(provider.generate([ChatMessage(role="user", content="hi")]))
    assert response.content == '{"ok": true}'


def test_mock_provider_is_scripted_and_stops():
    provider = MockProvider(model="scripted", responses=["one", "two"])
    first = asyncio.run(provider.generate([ChatMessage(role="user", content="a")]))
    second = asyncio.run(provider.generate([ChatMessage(role="user", content="b")]))
    assert first.content == "one"
    assert second.content == "two"
    with pytest.raises(ProviderError):
        asyncio.run(provider.generate([ChatMessage(role="user", content="c")]))


def test_create_provider_rejects_a_mock_without_a_script():
    provider = create_provider(
        ModelRoleConfig(provider="mock", model="scripted"),
        timeout=5,
    )
    with pytest.raises(ProviderError):
        provider.validate_ready()
