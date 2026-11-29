"""Anthropic Messages API adapter, stdlib only so every byte on the wire is visible.

The loop keeps history in a neutral format; this file translates it to and from Anthropic's.
  neutral messages:
    {"role": "user", "content": str}
    {"role": "assistant", "text": str, "tool_calls": [{"id","name","input"}], "native": <replayable>}
    {"role": "tool", "results": [{"id","name","content","is_error"}]}
  normalized reply: text, tool_calls, native, stop_reason, usage {in,out}, latency, quirks, raw
"""
import os
import time

from ._http import post_json

URL = "https://api.anthropic.com/v1/messages"


class Anthropic:
    name = "anthropic"

    def __init__(self, model="claude-haiku-5-5", max_tokens=2048):
        self.model = model
        self.max_tokens = max_tokens
        self.key = os.environ["ANTHROPIC_API_KEY"]

    def build(self, system, messages, tools):
        msgs = []
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                blocks = m.get("native")
                if blocks is None:
                    blocks = ([{"type": "text", "text": m["text"]}] if m["text"] else []) + [
                        {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["input"]}
                        for c in m["tool_calls"]]
                msgs.append({"role": "assistant", "content": blocks})
            else:
                msgs.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"], "is_error": r["is_error"]}
                    for r in m["results"]]})
        body = {"model": self.model, "max_tokens": self.max_tokens, "system": system, "messages": msgs}
        if tools:
            body["tools"] = tools
        return body

    def chat(self, system, messages, tools):
        t0 = time.time()
        raw, quirks = post_json(URL, {"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                                self.build(system, messages, tools))
        blocks = raw["content"]
        return {
            "text": "".join(b["text"] for b in blocks if b["type"] == "text"),
            "tool_calls": [{"id": b["id"], "name": b["name"], "input": b["input"]}
                           for b in blocks if b["type"] == "tool_use"],
            "native": blocks,
            "stop_reason": raw["stop_reason"],
            "usage": {"in": raw["usage"]["input_tokens"], "out": raw["usage"]["output_tokens"]},
            "latency": round(time.time() - t0, 2),
            "quirks": quirks,
            "raw": raw,
        }
