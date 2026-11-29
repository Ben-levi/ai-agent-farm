"""The whole agent: call the model, run its tool calls in the sandbox, append results, repeat.

Harness knobs live in a config dict (see harness/): tools, context policy, turn limit.
Hard limits (tokens, seconds) and a stop event let the runner and referee end a run from outside.
"""
import json
import time
from pathlib import Path

TOOLS = [
    {
        "name": "bash",
        "description": "Run a shell command in the sandbox. Working directory is /work. No internet.",
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
    {
        "name": "read_file",
        "description": "Read a text file from the workspace.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write a text file in the workspace (overwrites).",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
]


def _safe(workspace: Path, rel: str) -> Path:
    p = (workspace / rel).resolve()
    if workspace.resolve() not in p.parents and p != workspace.resolve():
        raise ValueError("path escapes workspace")
    return p


def run_tool(call, sandbox):
    name, args = call["name"], call["input"]
    try:
        if name == "bash":
            r = sandbox.exec(args["command"])
            out = (r["stdout"] + r["stderr"])[:8000]
            return f"exit_code={r['exit_code']}\n{out}", r["exit_code"] != 0
        if name == "read_file":
            return _safe(sandbox.workspace, args["path"]).read_text()[:8000], False
        if name == "write_file":
            p = _safe(sandbox.workspace, args["path"])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(args["content"])
            return f"wrote {len(args['content'])} chars", False
        return f"unknown tool {name}", True
    except Exception as e:  # tool errors go back to the model, not up the stack
        return f"error: {e}", True


def _files(workspace: Path, cap=200):
    out = []
    for p in sorted(Path(workspace).rglob("*")):
        if p.is_file() and len(out) < cap:
            out.append({"path": p.relative_to(workspace).as_posix(), "bytes": p.stat().st_size})
    return out


def _view(messages, policy):
    """What the model sees. 'truncate' keeps the newest tool results whole and shrinks older ones."""
    if not policy or policy.get("mode", "keep") == "keep":
        return messages
    keep_last = policy.get("keep_last", 2)
    tool_idx = [i for i, m in enumerate(messages) if m["role"] == "tool"]
    old = set(tool_idx[:-keep_last]) if keep_last else set(tool_idx)
    out = []
    for i, m in enumerate(messages):
        if i in old:
            m = {**m, "results": [{**r, "content": f"[older output removed, {len(r['content'])} chars]"} for r in m["results"]]}
        out.append(m)
    return out


def run(provider, system, task, sandbox, trace_path, max_turns=15, check=None, verbose=True, meta=None,
        harness=None, limits=None, stop_event=None, on_step=None):
    """Returns {"turns","tokens_in","tokens_out","score","quirks","error","stopped","seconds"}.

    limits: {"max_tokens": int, "max_seconds": float}; stop_event: threading.Event, set to end the run;
    on_step(turn, score, usage, info): called after every turn; info has the reply text and tool calls (cost meter, live view).
    History is kept in the neutral format described in providers/anthropic.py.
    """
    harness = harness or {}
    limits = limits or {}
    allowed = harness.get("tools") or [t["name"] for t in TOOLS]
    tools = [t for t in TOOLS if t["name"] in allowed]
    messages = [{"role": "user", "content": task}]
    trace = Path(trace_path)
    trace.parent.mkdir(parents=True, exist_ok=True)
    tin = tout = turn = 0
    quirks, error, stopped = [], None, None
    score = check(sandbox.workspace) if check else None
    t_start = time.time()

    def should_stop():
        if stop_event is not None and stop_event.is_set():
            return "stopped"
        if limits.get("max_tokens") and tin + tout >= limits["max_tokens"]:
            return "limit:tokens"
        if limits.get("max_seconds") and time.time() - t_start >= limits["max_seconds"]:
            return "limit:time"
        return None

    with trace.open("w", encoding="utf-8") as f:
        f.write(json.dumps({
            "type": "meta", "ts": t_start, "provider": provider.name, "model": provider.model,
            "system": system, "task": task, "max_turns": max_turns, "initial_score": score,
            "tools": allowed, "context": harness.get("context"), "limits": limits,
            "sandbox": {"name": sandbox.name, "limits": sandbox.limits, "network": "none"},
            "files_before": _files(sandbox.workspace), **(meta or {}),
        }, ensure_ascii=False) + "\n")
        for turn in range(1, max_turns + 1):
            stopped = should_stop()
            if stopped:
                turn -= 1
                break
            try:
                reply = provider.chat(system, _view(messages, harness.get("context")), tools)
            except RuntimeError as e:
                error = str(e)
                f.write(json.dumps({"type": "step", "ts": time.time(), "turn": turn, "model": provider.model, "error": error}) + "\n")
                if verbose:
                    print(f"[turn {turn}] provider error: {error[:300]}")
                break
            tin += reply["usage"]["in"]
            tout += reply["usage"]["out"]
            quirks += reply["quirks"]
            messages.append({"role": "assistant", "text": reply["text"],
                             "tool_calls": reply["tool_calls"], "native": reply["native"]})
            if verbose and reply["text"]:
                print(f"\n[turn {turn}] model: {reply['text']}")
            results = []
            for call in reply["tool_calls"]:
                if verbose:
                    print(f"[turn {turn}] tool {call['name']}: {json.dumps(call['input'])[:200]}")
                if call["name"] not in allowed:
                    out, is_err = f"tool {call['name']} is not available", True
                else:
                    out, is_err = run_tool(call, sandbox)
                if verbose:
                    print(f"           -> {out[:200]!r}")
                results.append({"id": call["id"], "name": call["name"], "content": out, "is_error": is_err})
            score = check(sandbox.workspace) if check else None
            f.write(json.dumps({
                "type": "step", "ts": time.time(), "turn": turn, "model": provider.model, "provider": provider.name,
                "history_len": len(messages), "reply": reply["raw"], "tool_calls": reply["tool_calls"],
                "tool_results": results, "usage": reply["usage"], "stop_reason": reply["stop_reason"],
                "latency": reply["latency"], "quirks": reply["quirks"], "score": score,
            }, ensure_ascii=False) + "\n")
            if on_step:
                on_step(turn, score, reply["usage"], {"text": reply["text"], "calls": reply["tool_calls"]})
            if not reply["tool_calls"]:
                break
            messages.append({"role": "tool", "results": results})
        summary = {"turns": turn, "tokens_in": tin, "tokens_out": tout, "score": score, "quirks": quirks,
                   "error": error, "stopped": stopped, "seconds": round(time.time() - t_start, 2)}
        f.write(json.dumps({"type": "summary", "ts": time.time(), **summary,
                            "files_after": _files(sandbox.workspace)}, ensure_ascii=False) + "\n")
    return summary
