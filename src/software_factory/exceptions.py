"""Error types raised by the factory.

Callers should catch :class:`SoftwareFactoryError` when they want a user-facing
failure. Permission failures stay distinct so the workflow can report them
without treating them as model or filesystem bugs.
"""


class SoftwareFactoryError(Exception):
    """Base class for expected factory failures."""


class ConfigError(SoftwareFactoryError):
    """Configuration is missing or invalid."""


class ProviderError(SoftwareFactoryError):
    """An LLM provider failed or is not usable."""


class PermissionDenied(SoftwareFactoryError):
    """An action is blocked by the permission manager."""


class ToolError(SoftwareFactoryError):
    """A tool rejected a call or could not complete it."""


class WorkspaceError(SoftwareFactoryError):
    """A repository workspace could not be created or used safely."""


class AgentError(SoftwareFactoryError):
    """An agent did not produce a usable structured result."""
