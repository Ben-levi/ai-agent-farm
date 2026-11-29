"""make("provider:model") builds an adapter. A bare model name means Anthropic.

Examples: claude-haiku-5-5 | gemini:gemini-2.5-flash | groq:llama-3.3-70b-versatile | openrouter:<id>
"""
from .anthropic import Anthropic
from .gemini import Gemini
from .openai_compat import ENDPOINTS, OpenAICompat


def make(spec: str):
    provider, _, model = spec.partition(":")
    if not model:
        return Anthropic(spec)
    if provider == "anthropic":
        return Anthropic(model)
    if provider == "gemini":
        return Gemini(model)
    if provider == "mock":
        from .mock import Mock
        return Mock(model)
    if provider in ENDPOINTS:
        return OpenAICompat(provider, model)
    raise ValueError(f"unknown provider {provider!r}")
