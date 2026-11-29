"""USD per 1M tokens: (input, output). Anthropic first-party rates as of 2026-10.

Haiku 5.5 is quoted for prompts up to 100K tokens ($0.50 / $2.50 beyond), which the puzzles never reach.
Free-tier providers cost nothing; they are limited by rate, not money. Add models here as you use them.
"""
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
FREE_PROVIDERS = {"gemini", "groq", "openrouter", "mock"}


def cost(provider: str, model: str, tokens_in: int, tokens_out: int):
    """Dollars for one run, or None when the price of a paid model isn't known."""
    if provider in FREE_PROVIDERS:
        return 0.0
    p = PRICES.get(model)
    if not p:
        return None
    return round((tokens_in * p[0] + tokens_out * p[1]) / 1_000_000, 6)
