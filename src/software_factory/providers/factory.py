"""Build a provider for each agent role from configuration."""

from __future__ import annotations

import os

from software_factory.config.schema import ROLES, ModelRoleConfig, Settings
from software_factory.exceptions import ConfigError, ProviderError
from software_factory.providers.base import LLMProvider, register_provider
from software_factory.providers.gemini import GeminiProvider
from software_factory.providers.mock import MockProvider
from software_factory.providers.ollama import OllamaProvider
from software_factory.providers.openai import OpenAIProvider

_BUILDERS = {
    "openai": "openai",
    "gemini": "gemini",
    "ollama": "ollama",
    "mock": "mock",
}


def register_provider_class(name: str, builder: str) -> None:
    """Register a provider name.

    Built-in construction supports ``openai``, ``gemini``, ``ollama``, and
    ``mock``. Additional names still need a builder added in ``create_provider``
    or a prebuilt instance passed as an override. Registration exists so
    configuration validation can accept an extension the process installed.
    """

    register_provider(name)
    _BUILDERS[name] = builder


class ProviderFactory:
    """Cache one provider instance per role.

    Caching matters for the mock provider: a fresh instance would reload its
    script and repeat earlier responses.
    """

    def __init__(
        self,
        settings: Settings,
        overrides: dict[str, LLMProvider] | None = None,
    ) -> None:
        self.settings = settings
        self.overrides = overrides or {}
        self._cache: dict[str, LLMProvider] = {}

    def for_role(self, role: str) -> LLMProvider:
        if role not in ROLES and role not in self.overrides:
            raise ConfigError(f"Unknown agent role '{role}'")
        if role in self.overrides:
            return self.overrides[role]
        if role not in self._cache:
            spec = self.settings.models.for_role(role)
            self._cache[role] = create_provider(
                spec,
                timeout=self.settings.workflow.llm_timeout_seconds,
            )
        return self._cache[role]


def create_provider(spec: ModelRoleConfig, *, timeout: float) -> LLMProvider:
    common = dict(
        model=spec.model,
        temperature=spec.temperature,
        max_output_tokens=spec.max_output_tokens,
        timeout=timeout,
    )
    if spec.provider == "openai":
        return OpenAIProvider(
            api_key=_read_secret(spec, "OPENAI_API_KEY"),
            base_url=spec.base_url or "https://api.openai.com/v1",
            **common,
        )
    if spec.provider == "gemini":
        return GeminiProvider(
            api_key=_read_secret(spec, "GEMINI_API_KEY", "GOOGLE_API_KEY"),
            base_url=spec.base_url or "https://generativelanguage.googleapis.com/v1beta",
            **common,
        )
    if spec.provider == "ollama":
        return OllamaProvider(
            base_url=spec.base_url or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
            **common,
        )
    if spec.provider == "mock":
        return MockProvider(script_path=spec.script_path, **common)
    raise ProviderError(
        f"Provider '{spec.provider}' is registered but this process has no builder for it. "
        "Add a branch in software_factory.providers.factory.create_provider."
    )


def _read_secret(spec: ModelRoleConfig, *defaults: str) -> str:
    names = [spec.api_key_env] if spec.api_key_env else list(defaults)
    for name in names:
        if not name:
            continue
        value = os.environ.get(name)
        if value:
            return value
    return ""
