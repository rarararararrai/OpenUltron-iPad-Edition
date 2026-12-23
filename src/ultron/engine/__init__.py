"""Inference Engine primitive — LLM runtime management."""

from __future__ import annotations

# Keep the common engines registered, but defer optional SDKs such as LiteLLM
# and Gemma.cpp until a caller actually needs them. Importing those optional
# stacks during API startup can consume most of a small hosted container's RAM.
import ultron.engine.nim  # noqa: F401
import ultron.engine.ollama  # noqa: F401
import ultron.engine.openai_compat_engines  # noqa: F401
from ultron.engine._base import (
    EngineConnectionError,
    EngineContextLengthError,
    InferenceEngine,
    looks_like_context_length_error,
    messages_to_dicts,
)
from ultron.engine._discovery import discover_engines, discover_models, get_engine

__all__ = [
    "EngineConnectionError",
    "EngineContextLengthError",
    "InferenceEngine",
    "discover_engines",
    "discover_models",
    "get_engine",
    "looks_like_context_length_error",
    "messages_to_dicts",
]
