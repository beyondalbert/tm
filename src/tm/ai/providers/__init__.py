from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from tm.ai.providers.base import Provider, StreamOptions

if TYPE_CHECKING:
    from tm.ai.providers.anthropic import AnthropicProvider
    from tm.ai.providers.google import GoogleProvider
    from tm.ai.providers.openai_compat import OpenAICompatProvider, message_to_openai

__all__ = [
    "AnthropicProvider",
    "GoogleProvider",
    "OpenAICompatProvider",
    "Provider",
    "StreamOptions",
    "message_to_openai",
]

_LAZY = {
    "AnthropicProvider": ("tm.ai.providers.anthropic", "AnthropicProvider"),
    "GoogleProvider": ("tm.ai.providers.google", "GoogleProvider"),
    "OpenAICompatProvider": ("tm.ai.providers.openai_compat", "OpenAICompatProvider"),
    "message_to_openai": ("tm.ai.providers.openai_compat", "message_to_openai"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr = target
    value = getattr(importlib.import_module(module_name), attr)
    globals()[name] = value
    return value
