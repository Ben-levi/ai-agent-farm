"""Google Gemini (generateContent) adapter. Gemini gives tool calls no ids, so we make them up.

The model's own reply parts are stored as 'native' and replayed untouched next turn, because newer
Gemini models attach thought signatures to function calls that must be sent back.
"""
import os
import time

from ._http import post_json

BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class Gemini:
    name = "gemini"

    def __init__(self, model="gemini-2.5-flash", max_tokens=4096):
        self.model = model
        self.max_tokens = max_tokens
        self.key = os.environ["GEMINI_API_KEY"]
        self._n = 0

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
                contents.append({"role": "model", "parts": parts})
            else:
                contents.append({"role": "user", "parts": [
                    {"functionResponse": {"name": r["name"], "response": {"result": r["content"]}}}
                    for r in m["results"]]})
        decls = [{"name": t["name"], "description": t["description"], "parameters": t["input_schema"]} for t in tools]
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"maxOutputTokens": self.max_tokens},
        }
        if decls:
            body["tools"] = [{"functionDeclarations": decls}]
        return body

    def chat(self, system, messages, tools):
        t0 = time.time()
        raw, quirks = post_json(f"{BASE}/{self.model}:generateContent", {"x-goog-api-key": self.key},
                                self.build(system, messages, tools))
        cand = (raw.get("candidates") or [{}])[0]
        parts = (cand.get("content") or {}).get("parts") or []
        if not parts:
            quirks.append("empty_reply")
        calls = []
        for p in parts:
            if "functionCall" in p:
                self._n += 1
                calls.append({"id": f"call_{self._n}", "name": p["functionCall"]["name"],
                              "input": p["functionCall"].get("args") or {}})
        u = raw.get("usageMetadata") or {}
        return {
            "text": "".join(p.get("text", "") for p in parts if not p.get("thought")),
            "tool_calls": calls,
            "native": parts or None,
            "stop_reason": cand.get("finishReason"),
            "usage": {"in": u.get("promptTokenCount", 0),
                      "out": u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)},
            "latency": round(time.time() - t0, 2),
            "quirks": quirks,
            "raw": raw,
        }
