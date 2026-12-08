"""Anthropic Messages API adapter, stdlib only so every byte on the wire is visible.

The loop keeps history in a neutral format; this file translates it to and from Anthropic's.
  neutral messages:
    {"role": "user", "content": str}
    {"role": "assistant", "text": str, "tool_calls": [{"id","name","input"}], "native": <replayable>,
     "strip_thinking": bool (set when earlier history was edited; reasoning blocks are then left out)}
    {"role": "tool", "results": [{"id","name","content","is_error"}]}
  normalized reply: text, thinking, tool_calls, native, stop_reason, usage {in,out}, latency, quirks, raw

Options (a harness's "model_options"):
  effort        low | medium | high | xhigh | max   (Haiku 5.5 defaults to medium)
  thinking      adaptive (default) | disabled       (disabled is refused at xhigh/max)
  show_thinking true (default): ask for summarized reasoning, so traces show how the agent thought
  max_tokens    default 8192; reasoning counts toward it on current models
If the API answers 400 to a request carrying these optional fields, the adapter retries once without them, with all
reasoning blocks dropped from history, records the quirk "options_rejected", and stays plain for the rest of the run.
"""
import os
import time

from ._http import APIError, post_json

URL = "https://api.anthropic.com/v1/messages"
KNOWN_OPTIONS = {"effort", "thinking", "show_thinking", "max_tokens"}
REASONING = ("thinking", "redacted_thinking")


class Anthropic:
    name = "anthropic"

    def __init__(self, model="claude-haiku-5-5", max_tokens=8192, options=None):
        options = dict(options or {})
        self.model = model
        self.max_tokens = int(options.pop("max_tokens", max_tokens))
        self.options = options
        self.key = os.environ["ANTHROPIC_API_KEY"]
        self._plain = False
        self._ignored = sorted(set(options) - KNOWN_OPTIONS)

    def _extras(self):
        if self._plain:
            return {}
        o, extra = self.options, {}
        if o.get("thinking") == "disabled":
            extra["thinking"] = {"type": "disabled"}
        elif o.get("show_thinking", True):
            extra["thinking"] = {"type": "adaptive", "display": "summarized"}
        if o.get("effort"):
            extra["output_config"] = {"effort": o["effort"]}
        return extra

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
                if m.get("strip_thinking") or self._plain:
                    blocks = [b for b in blocks if b.get("type") not in REASONING]
                msgs.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "(no reply)"}]})
            else:
                msgs.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"], "is_error": r["is_error"]}
                    for r in m["results"]]})
        body = {"model": self.model, "max_tokens": self.max_tokens, "system": system, "messages": msgs}
        if tools:
            body["tools"] = tools
        return {**body, **self._extras()}

    def chat(self, system, messages, tools):
        t0 = time.time()
        headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        early = []
        try:
            raw, quirks = post_json(URL, headers, self.build(system, messages, tools))
        except APIError as e:
            if e.status != 400 or self._plain or not self._extras():
                raise
            self._plain = True
            early.append("options_rejected: " + e.short())
            raw, quirks = post_json(URL, headers, self.build(system, messages, tools))
        if self._ignored:
            early.append("options_ignored: " + ",".join(self._ignored))
            self._ignored = []
        blocks = raw.get("content") or []
        stop = raw.get("stop_reason")
        if stop == "max_tokens":
            early.append("max_tokens")
        elif stop == "refusal":
            early.append(f"refusal:{(raw.get('stop_details') or {}).get('category')}")
        usage = raw.get("usage") or {}
        return {
            "text": "".join(b.get("text", "") for b in blocks if b.get("type") == "text"),
            "thinking": "\n\n".join(b["thinking"] for b in blocks if b.get("type") == "thinking" and b.get("thinking")),
            "tool_calls": [{"id": b["id"], "name": b["name"], "input": b["input"]}
                           for b in blocks if b.get("type") == "tool_use"],
            "native": blocks,
            "stop_reason": stop,
            "usage": {"in": usage.get("input_tokens", 0), "out": usage.get("output_tokens", 0)},
            "latency": round(time.time() - t0, 2),
            "quirks": early + quirks,
            "raw": raw,
        }
