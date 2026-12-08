"""Google Gemini (generateContent) adapter. Gemini gives tool calls no ids, so we make them up.

The model's own reply parts are stored as 'native' and replayed untouched next turn, because newer
Gemini models attach thought signatures to function calls that must be sent back.

Options (a harness's "model_options"): show_thinking (default true: includeThoughts, so traces get Gemini's thought
summaries), max_tokens (default 4096). Others are ignored and reported once as a quirk. A 400 on a request carrying
the thinking config is retried once without it ("options_rejected"), and the adapter stays plain afterwards.
"""
import os
import time

from ._http import APIError, post_json

BASE = "https://generativelanguage.googleapis.com/v1beta/models"
KNOWN_OPTIONS = {"show_thinking", "max_tokens"}


class Gemini:
    name = "gemini"

    def __init__(self, model="gemini-2.5-flash", max_tokens=4096, options=None):
        options = dict(options or {})
        self.model = model
        self.max_tokens = int(options.pop("max_tokens", max_tokens))
        self.options = options
        self.key = os.environ["GEMINI_API_KEY"]
        self._n = 0
        self._plain = False
        self._ignored = sorted(set(options) - KNOWN_OPTIONS)

    def build(self, system, messages, tools):
        contents = []
        for m in messages:
            if m["role"] == "user":
                contents.append({"role": "user", "parts": [{"text": m["content"]}]})
            elif m["role"] == "assistant":
                parts = m.get("native")
                if parts is None:
                    parts = ([{"text": m["text"]}] if m["text"] else []) + [
                        {"functionCall": {"name": c["name"], "args": c["input"]}} for c in m["tool_calls"]]
                if m.get("strip_thinking"):
                    parts = [p for p in parts if not p.get("thought")]
                contents.append({"role": "model", "parts": parts or [{"text": "(no reply)"}]})
            else:
                contents.append({"role": "user", "parts": [
                    {"functionResponse": {"name": r["name"], "response": {"result": r["content"]}}}
                    for r in m["results"]]})
        decls = [{"name": t["name"], "description": t["description"], "parameters": t["input_schema"]} for t in tools]
        config = {"maxOutputTokens": self.max_tokens}
        if not self._plain and self.options.get("show_thinking", True):
            config["thinkingConfig"] = {"includeThoughts": True}
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents, "generationConfig": config}
        if decls:
            body["tools"] = [{"functionDeclarations": decls}]
        return body

    def chat(self, system, messages, tools):
        t0 = time.time()
        url, headers = f"{BASE}/{self.model}:generateContent", {"x-goog-api-key": self.key}
        early = []
        try:
            raw, quirks = post_json(url, headers, self.build(system, messages, tools))
        except APIError as e:
            if e.status != 400 or self._plain or not self.options.get("show_thinking", True):
                raise
            self._plain = True
            early.append("options_rejected: " + e.short())
            raw, quirks = post_json(url, headers, self.build(system, messages, tools))
        if self._ignored:
            early.append("options_ignored: " + ",".join(self._ignored))
            self._ignored = []
        cand = (raw.get("candidates") or [{}])[0]
        parts = (cand.get("content") or {}).get("parts") or []
        if not parts:
            early.append("empty_reply")
        calls = []
        for p in parts:
            if "functionCall" in p:
                self._n += 1
                calls.append({"id": f"call_{self._n}", "name": p["functionCall"]["name"],
                              "input": p["functionCall"].get("args") or {}})
        u = raw.get("usageMetadata") or {}
        return {
            "text": "".join(p.get("text", "") for p in parts if not p.get("thought")),
            "thinking": "\n\n".join(p["text"] for p in parts if p.get("thought") and p.get("text")),
            "tool_calls": calls,
            "native": parts or None,
            "stop_reason": cand.get("finishReason"),
            "usage": {"in": u.get("promptTokenCount", 0),
                      "out": u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)},
            "latency": round(time.time() - t0, 2),
            "quirks": early + quirks,
            "raw": raw,
        }
