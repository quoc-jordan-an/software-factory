"""Dependencies closed over by the workflow graph."""

from __future__ import annotations

from dataclasses import dataclass

from software_factory.config.schema import Settings
from software_factory.logging_utils import TaskLogger
from software_factory.providers.factory import ProviderFactory
from software_factory.security.permissions import PermissionManager


@dataclass
class Runtime:
    settings: Settings
    providers: ProviderFactory
    permissions: PermissionManager
    logger: TaskLogger
