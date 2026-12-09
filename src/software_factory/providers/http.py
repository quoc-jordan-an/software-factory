"""Shared HTTP helpers for hosted providers."""

from __future__ import annotations

import httpx

from software_factory.logging_utils import redact


def format_http_error(response: httpx.Response) -> str:
    body = response.text[:500].replace("\n", " ")
    return redact(f"HTTP {response.status_code}: {body}")
