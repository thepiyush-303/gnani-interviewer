"""Is AI available, and in which mode (decisions.md D21, D22)?

- ``ai``: Claude is called. A key in the settings, ``ANTHROPIC_API_KEY`` or
  ``ANTHROPIC_AUTH_TOKEN`` in the environment, or an ``ant auth login`` sign-in.
- ``fake``: sample replies (``AI_MODE=fake``, development and tests only).
- ``library_only``: no AI. Drafts come from the starter library, labelled
  "Made without AI"; chat says AI isn't set up.

Finding a sign-in sends no request: the SDK's own credential lookup reads only
local configuration. Whether the key or sign-in actually works (and has credits)
shows on the first call.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Literal

from interviewer_api.settings import ApiSettings

AiMode = Literal["ai", "fake", "library_only"]

_CACHE_SECONDS = 60.0
_cache: tuple[float, bool] | None = None


@dataclass(frozen=True)
class AiAvailability:
    mode: AiMode
    reason: str


def _sign_in_found() -> bool:
    """An ``ant auth login`` profile (or other SDK credential) on this machine."""
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < _CACHE_SECONDS:
        return _cache[1]
    try:
        from anthropic.lib.credentials import default_credentials

        found = default_credentials() is not None
    except Exception:  # a broken profile counts as "not set up"
        found = False
    _cache = (now, found)
    return found


def configured_key(settings: ApiSettings) -> str | None:
    key = settings.anthropic_api_key
    value = key.get_secret_value().strip() if key is not None else ""
    return value or None


def ai_availability(settings: ApiSettings) -> AiAvailability:
    if settings.ai_mode == "off":
        return AiAvailability("library_only", "AI is turned off (AI_MODE=off).")
    if settings.ai_mode == "fake":
        return AiAvailability("fake", "Test mode: sample AI replies (AI_MODE=fake).")
    if configured_key(settings):
        return AiAvailability("ai", "Using the Claude API key from the settings.")
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return AiAvailability("ai", "Using the Claude API key from the environment.")
    if _sign_in_found():
        return AiAvailability("ai", "Using the Claude sign-in on this machine (ant auth login).")
    return AiAvailability(
        "library_only",
        "No Claude key or sign-in found. Run `ant auth login`, or set ANTHROPIC_API_KEY.",
    )
