"""Adapter for any OpenAI-compatible /chat/completions API. Groq and OpenRouter both speak this."""
import json
import os
import time

from ._http import post_json

ENDPOINTS = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
}


class OpenAICompat:
    def __init__(self, provider, model, max_tokens=2048):
        self.name = provider
        self.url, key_env = ENDPOINTS[provider]
        self.key = os.environ[key_env]
        self.model = model
        self.max_tokens = max_tokens

    def build(self, system, messages, tools):
        msgs = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                a = {"role": "assistant", "content": m["text"] or None}
                if m["tool_calls"]:
                    a["tool_calls"] = [{"id": c["id"], "type": "function",
                                        "function": {"name": c["name"], "arguments": json.dumps(c["input"])}}
                                       for c in m["tool_calls"]]
                msgs.append(a)
            else:
                msgs += [{"role": "tool", "tool_call_id": r["id"], "content": r["content"]} for r in m["results"]]
        fn = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                "parameters": t["input_schema"]}} for t in tools]
        body = {"model": self.model, "max_tokens": self.max_tokens, "messages": msgs}
        if fn:
            body["tools"] = fn
        return body

    def chat(self, system, messages, tools):
        t0 = time.time()
        raw, quirks = post_json(self.url, {"authorization": f"Bearer {self.key}"},
                                self.build(system, messages, tools))
        choice = raw["choices"][0]
        msg = choice["message"]
        calls = []
        for i, c in enumerate(msg.get("tool_calls") or []):
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
                if not isinstance(args, dict):
                    raise ValueError
            except (ValueError, TypeError):
                quirks.append("bad_tool_args")
                args = {"__raw": str(c["function"].get("arguments"))[:500]}
            calls.append({"id": c.get("id") or f"call_{i}", "name": c["function"]["name"], "input": args})
        u = raw.get("usage") or {}
        return {
            "text": msg.get("content") or "",
            "tool_calls": calls,
            "native": None,
            "stop_reason": choice.get("finish_reason"),
            "usage": {"in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0)},
            "latency": round(time.time() - t0, 2),
            "quirks": quirks,
            "raw": raw,
        }
