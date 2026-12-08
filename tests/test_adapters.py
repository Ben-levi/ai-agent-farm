import os
import unittest
from unittest import mock

from agent.loop import TOOLS
from agent.providers import anthropic, gemini, make, openai_compat
from agent.providers._http import APIError

os.environ.setdefault("ANTHROPIC_API_KEY", "test-not-a-key")
os.environ.setdefault("GEMINI_API_KEY", "test-not-a-key")
os.environ.setdefault("GROQ_API_KEY", "test-not-a-key")
os.environ.setdefault("OPENROUTER_API_KEY", "test-not-a-key")

HISTORY = [
    {"role": "user", "content": "do it"},
    {"role": "assistant", "text": "running", "tool_calls": [{"id": "c1", "name": "bash", "input": {"command": "ls"}}],
     "native": [{"type": "thinking", "thinking": "plan", "signature": "sig"}, {"type": "text", "text": "running"},
                {"type": "tool_use", "id": "c1", "name": "bash", "input": {"command": "ls"}}]},
    {"role": "tool", "results": [{"id": "c1", "name": "bash", "content": "a.txt", "is_error": False}]},
]


class FakePost:
    """Replaces post_json: returns queued replies or raises queued errors, and records request bodies."""

    def __init__(self, *items):
        self.items, self.bodies = list(items), []

    def __call__(self, url, headers, body, **kw):
        self.bodies.append(body)
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, []


ANTHROPIC_REPLY = {"content": [{"type": "thinking", "thinking": "I should count", "signature": "s"},
                               {"type": "text", "text": "counting"},
                               {"type": "tool_use", "id": "t1", "name": "bash", "input": {"command": "wc -l *"}}],
                   "stop_reason": "tool_use", "usage": {"input_tokens": 100, "output_tokens": 20}}


class AnthropicTests(unittest.TestCase):
    def test_request_shape_and_default_reasoning_summary(self):
        body = anthropic.Anthropic().build("sys", HISTORY, TOOLS)
        self.assertEqual(body["messages"][2]["content"][0]["type"], "tool_result")
        self.assertEqual([b["type"] for b in body["messages"][1]["content"]], ["thinking", "text", "tool_use"])
        self.assertEqual(body["thinking"], {"type": "adaptive", "display": "summarized"})
        self.assertNotIn("output_config", body)
        self.assertEqual(body["max_tokens"], 8192)

    def test_options_map_to_api_fields(self):
        a = anthropic.Anthropic(options={"effort": "low", "max_tokens": 4000})
        body = a.build("sys", HISTORY, TOOLS)
        self.assertEqual(body["output_config"], {"effort": "low"})
        self.assertEqual(body["max_tokens"], 4000)
        off = anthropic.Anthropic(options={"thinking": "disabled"}).build("sys", HISTORY, [])
        self.assertEqual(off["thinking"], {"type": "disabled"})
        self.assertNotIn("tools", off)

    def test_strip_thinking_drops_reasoning_blocks_only(self):
        hist = [dict(m) for m in HISTORY]
        hist[1]["strip_thinking"] = True
        blocks = anthropic.Anthropic().build("sys", hist, TOOLS)["messages"][1]["content"]
        self.assertEqual([b["type"] for b in blocks], ["text", "tool_use"])

    def test_reply_parsing(self):
        fake = FakePost(ANTHROPIC_REPLY)
        with mock.patch.object(anthropic, "post_json", fake):
            r = anthropic.Anthropic().chat("sys", HISTORY, TOOLS)
        self.assertEqual(r["text"], "counting")
        self.assertEqual(r["thinking"], "I should count")
        self.assertEqual(r["tool_calls"][0]["input"], {"command": "wc -l *"})
        self.assertEqual(r["usage"], {"in": 100, "out": 20})

    def test_400_falls_back_once_without_options_and_stays_plain(self):
        fake = FakePost(APIError(400, '{"error": {"message": "thinking.display: unknown field"}}'), ANTHROPIC_REPLY, ANTHROPIC_REPLY)
        a = anthropic.Anthropic()
        with mock.patch.object(anthropic, "post_json", fake):
            r = a.chat("sys", HISTORY, TOOLS)
            a.chat("sys", HISTORY, TOOLS)
        self.assertIn("thinking", fake.bodies[0])
        self.assertNotIn("thinking", fake.bodies[1])
        self.assertNotIn("thinking", fake.bodies[2])
        self.assertTrue(any(q.startswith("options_rejected") for q in r["quirks"]))
        replayed = fake.bodies[1]["messages"][1]["content"]
        self.assertNotIn("thinking", [b["type"] for b in replayed])  # old reasoning blocks dropped too

    def test_other_errors_are_raised(self):
        for err in (APIError(401, "bad key"), APIError(500, "boom")):
            with mock.patch.object(anthropic, "post_json", FakePost(err)):
                with self.assertRaises(APIError):
                    anthropic.Anthropic().chat("sys", HISTORY, TOOLS)

    def test_quirks_for_stops_and_unknown_options(self):
        reply = dict(ANTHROPIC_REPLY, stop_reason="refusal", stop_details={"category": "cyber"})
        with mock.patch.object(anthropic, "post_json", FakePost(reply, ANTHROPIC_REPLY)):
            a = anthropic.Anthropic(options={"temperature": 0})
            first = a.chat("sys", HISTORY, TOOLS)
            second = a.chat("sys", HISTORY, TOOLS)
        self.assertIn("refusal:cyber", first["quirks"])
        self.assertIn("options_ignored: temperature", first["quirks"])
        self.assertNotIn("options_ignored: temperature", second["quirks"])
        self.assertNotIn("temperature", str(a.build("s", HISTORY, TOOLS)))


class GeminiTests(unittest.TestCase):
    def test_shape_and_thought_summaries(self):
        g = gemini.Gemini("x")
        body = g.build("sys", HISTORY, TOOLS)
        self.assertEqual(body["generationConfig"]["thinkingConfig"], {"includeThoughts": True})
        self.assertEqual(body["contents"][1]["role"], "model")
        reply = {"candidates": [{"content": {"parts": [{"text": "weighing options", "thought": True}, {"text": "ok"},
                                                        {"functionCall": {"name": "bash", "args": {"command": "ls"}}}]},
                                 "finishReason": "STOP"}],
                 "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3, "thoughtsTokenCount": 2}}
        with mock.patch.object(gemini, "post_json", FakePost(reply)):
            r = g.chat("sys", HISTORY, TOOLS)
        self.assertEqual((r["text"], r["thinking"]), ("ok", "weighing options"))
        self.assertEqual(r["tool_calls"][0]["name"], "bash")
        self.assertEqual(r["usage"], {"in": 5, "out": 5})

    def test_400_drops_thinking_config(self):
        ok = {"candidates": [{"content": {"parts": [{"text": "hi"}]}}], "usageMetadata": {}}
        fake = FakePost(APIError(400, "includeThoughts not supported"), ok)
        with mock.patch.object(gemini, "post_json", fake):
            r = gemini.Gemini("x").chat("sys", HISTORY, TOOLS)
        self.assertNotIn("thinkingConfig", fake.bodies[1]["generationConfig"])
        self.assertTrue(r["quirks"][0].startswith("options_rejected"))


class OpenAICompatTests(unittest.TestCase):
    def test_shape(self):
        body = openai_compat.OpenAICompat("groq", "x").build("sys", HISTORY, TOOLS)
        self.assertEqual(body["messages"][2]["tool_calls"][0]["function"]["name"], "bash")
        self.assertEqual(body["messages"][3], {"role": "tool", "tool_call_id": "c1", "content": "a.txt"})

    def test_reasoning_bad_args_and_length(self):
        reply = {"choices": [{"message": {"content": "", "reasoning": "think think",
                                          "tool_calls": [{"id": "a", "function": {"name": "bash", "arguments": "{not json"}}]},
                              "finish_reason": "length"}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}
        with mock.patch.object(openai_compat, "post_json", FakePost(reply)):
            r = openai_compat.OpenAICompat("openrouter", "x").chat("sys", HISTORY, TOOLS)
        self.assertEqual(r["thinking"], "think think")
        self.assertIn("bad_tool_args", r["quirks"])
        self.assertIn("max_tokens", r["quirks"])
        self.assertIn("__raw", r["tool_calls"][0]["input"])


class MakeTests(unittest.TestCase):
    def test_routing_and_options(self):
        self.assertIsInstance(make("claude-haiku-5-5"), anthropic.Anthropic)
        self.assertIsInstance(make("gemini:gemini-2.5-flash"), gemini.Gemini)
        self.assertEqual(make("groq:llama").name, "groq")
        self.assertEqual(make("claude-haiku-5-5", {"effort": "high"}).options, {"effort": "high"})
        self.assertEqual(make("mock:2:0:1").turns, 2)
        with self.assertRaises(ValueError):
            make("nobody:model")

    def test_api_error_short(self):
        e = APIError(400, '{"type": "error", "error": {"message": "bad field"}}')
        self.assertEqual(e.short(), "400 bad field")
        self.assertEqual(str(APIError(401, "x")), "API 401: x")


if __name__ == "__main__":
    unittest.main()
