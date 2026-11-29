"""Conformance test for provider adapters.

Offline (default): builds each adapter's request body from one sample conversation and checks its shape.
Live:  python -m farm.adapter_test gemini:gemini-2.5-flash groq:<model> openrouter:<model> claude-haiku-5-5
       asks each model to call a tool once, feeds the result back, and expects a final text reply.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.loop import TOOLS
from agent.providers import make
from farm.run_one import load_env

SAMPLE = [
    {"role": "user", "content": "do it"},
    {"role": "assistant", "text": "running", "native": None,
     "tool_calls": [{"id": "c1", "name": "bash", "input": {"command": "ls"}}]},
    {"role": "tool", "results": [{"id": "c1", "name": "bash", "content": "a.txt", "is_error": False}]},
]


def offline() -> bool:
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
        os.environ.setdefault(k, "dummy")
    checks = {
        "anthropic": lambda b: b["messages"][2]["content"][0]["type"] == "tool_result"
        and b["messages"][1]["content"][1]["type"] == "tool_use",
        "gemini": lambda b: b["contents"][1]["role"] == "model"
        and "functionCall" in b["contents"][1]["parts"][1]
        and "functionResponse" in b["contents"][2]["parts"][0],
        "groq": lambda b: b["messages"][2]["tool_calls"][0]["function"]["name"] == "bash"
        and b["messages"][3]["role"] == "tool" and b["tools"][0]["type"] == "function",
        "openrouter": lambda b: b["messages"][3]["tool_call_id"] == "c1",
    }
    ok = True
    for spec, name in [("claude-haiku-5-5", "anthropic"), ("gemini:x", "gemini"), ("groq:x", "groq"), ("openrouter:x", "openrouter")]:
        body = make(spec).build("sys", SAMPLE, TOOLS)
        good = bool(checks[name](body))
        ok &= good
        print(f"{'PASS' if good else 'FAIL'}  {name} request shape")
    return ok


class _Box:
    """Stand-in tool result so the live test needs no Docker."""


def live(specs) -> bool:
    ok = True
    for spec in specs:
        try:
            p = make(spec)
            msgs = [{"role": "user", "content": "Call the bash tool once with command 'echo hello', then tell me what it printed."}]
            r1 = p.chat("You are a careful agent. Use tools when asked.", msgs, TOOLS)
            if not r1["tool_calls"]:
                raise AssertionError(f"no tool call (text={r1['text'][:80]!r}, quirks={r1['quirks']})")
            call = r1["tool_calls"][0]
            msgs.append({"role": "assistant", "text": r1["text"], "tool_calls": r1["tool_calls"], "native": r1["native"]})
            msgs.append({"role": "tool", "results": [{"id": call["id"], "name": call["name"], "content": "exit_code=0\nhello\n", "is_error": False}]})
            r2 = p.chat("You are a careful agent. Use tools when asked.", msgs, TOOLS)
            assert "hello" in r2["text"].lower(), f"final reply missing result: {r2['text'][:80]!r}"
            print(f"PASS  {spec}  tokens in/out {r1['usage']['in'] + r2['usage']['in']}/{r1['usage']['out'] + r2['usage']['out']}  quirks={r1['quirks'] + r2['quirks']}")
        except Exception as e:
            ok = False
            print(f"FAIL  {spec}  {type(e).__name__}: {str(e)[:300]}")
    return ok


if __name__ == "__main__":
    load_env()
    good = live(sys.argv[1:]) if len(sys.argv) > 1 else offline()
    sys.exit(0 if good else 1)
