"""make("provider:model", options) builds an adapter. A bare model name means Anthropic.

Examples: claude-haiku-5-5 | gemini:gemini-2.5-flash | groq:llama-3.3-70b-versatile | openrouter:<id> | mock:3:0.2:1
options: a harness's "model_options" dict (effort, thinking, show_thinking, max_tokens). Each adapter uses what its
provider supports and reports the rest once as an "options_ignored" quirk.
"""
from .anthropic import Anthropic
from .gemini import Gemini
from .openai_compat import ENDPOINTS, OpenAICompat


def make(spec: str, options=None):
    provider, _, model = spec.partition(":")
    if not model:
        return Anthropic(spec, options=options)
    if provider == "anthropic":
        return Anthropic(model, options=options)
    if provider == "gemini":
        return Gemini(model, options=options)
    if provider == "mock":
        from .mock import Mock
        return Mock(model, options=options)
    if provider in ENDPOINTS:
        return OpenAICompat(provider, model, options=options)
    raise ValueError(f"unknown provider {provider!r}")
