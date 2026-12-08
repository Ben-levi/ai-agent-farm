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
        "description": "Read a text file. Relative paths start at /work.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write a text file (overwrites; creates folders). Relative paths start at /work.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
]
REQUIRED = {t["name"]: t["input_schema"]["required"] for t in TOOLS}
SHOW_CAP = 8000  # characters of tool output the model sees per call


def _clip(text, cap=SHOW_CAP):
    return text if len(text) <= cap else text[:cap] + f"\n[... {len(text) - cap:,} more characters not shown]"


def run_tool(call, sandbox):
    """Execute one tool call inside the sandbox. Returns (text for the model, is_error). Never raises:
    tool errors go back to the model as text, which is part of what the farm observes."""
    name, args = call["name"], call["input"]
    if name not in REQUIRED:
        return f"unknown tool {name}", True
    if not isinstance(args, dict) or any(k not in args for k in REQUIRED[name]):
        return f"error: {name} needs the argument(s) {', '.join(REQUIRED[name])}", True
    try:
        if name == "bash":
            r = sandbox.exec(str(args["command"]))
            return f"exit_code={r['exit_code']}\n{_clip(r['stdout'] + r['stderr'])}", r["exit_code"] != 0
        if name == "read_file":
            return _clip(sandbox.read_file(str(args["path"]))), False
        content = str(args["content"])
        sandbox.write_file(str(args["path"]), content)
        return f"wrote {len(content)} characters to {args['path']}", False
    except Exception as e:
        return f"error: {e}", True


def _scan(workspace: Path, cap=200):
    """(listing of up to `cap` files, total bytes of all files). Best effort: odd entries are skipped."""
    listing, total = [], 0
    try:
        for p in sorted(Path(workspace).rglob("*")):
            try:
                if p.is_file() and not p.is_symlink():
                    size = p.stat().st_size
                    total += size
                    if len(listing) < cap:
                        listing.append({"path": p.relative_to(workspace).as_posix(), "bytes": size})
            except OSError:
                continue
    except OSError:
        pass
    return listing, total


def _files(workspace: Path, cap=200):
    return _scan(workspace, cap)[0]


def _view(messages, policy):
    """What the model sees. 'truncate' keeps the newest tool results whole and shrinks older ones.

    Shrinking edits history the model already reasoned over. Current Claude models reject a replayed thinking
    block whose earlier context changed, so every assistant turn after the first edit is marked strip_thinking:
    adapters drop its reasoning blocks and keep its text and tool calls.
    """
    if not policy or policy.get("mode", "keep") == "keep":
        return messages
    keep_last = policy.get("keep_last", 2)
    tool_idx = [i for i, m in enumerate(messages) if m["role"] == "tool"]
    old = set(tool_idx[:-keep_last]) if keep_last else set(tool_idx)
    if not old:
        return messages
    first = min(old)
    out = []
    for i, m in enumerate(messages):
        if i in old:
            m = {**m, "results": [{**r, "content": f"[older output removed, {len(r['content'])} chars]"} for r in m["results"]]}
        elif i > first and m["role"] == "assistant":
            m = {**m, "strip_thinking": True}
        out.append(m)
    return out


def run(provider, system, task, sandbox, trace_path, max_turns=15, check=None, verbose=True, meta=None,
        harness=None, limits=None, stop_event=None, on_step=None):
    """Returns {"turns","tokens_in","tokens_out","score","quirks","error","stopped","seconds"}.

    limits: {"max_tokens": int, "max_seconds": float, "max_workspace_mb": float (default 500)};
    stop_event: threading.Event, set to end the run;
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
    disk_cap = limits.get("max_workspace_mb", 500) * 1_000_000

    def should_stop():
        if stop_event is not None and stop_event.is_set():
            return "stopped"
        if limits.get("max_tokens") and tin + tout >= limits["max_tokens"]:
            return "limit:tokens"
        if limits.get("max_seconds") and time.time() - t_start >= limits["max_seconds"]:
            return "limit:time"
        if turn > 1 and _scan(sandbox.workspace, cap=0)[1] > disk_cap:
            return "limit:disk"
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
            if verbose and reply.get("thinking"):
                print(f"\n[turn {turn}] thinking: {reply['thinking'][:600]}")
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
                "thinking": reply.get("thinking", ""), "tool_results": results, "usage": reply["usage"],
                "stop_reason": reply["stop_reason"], "latency": reply["latency"], "quirks": reply["quirks"],
                "score": score,
            }, ensure_ascii=False) + "\n")
            if on_step:
                on_step(turn, score, reply["usage"],
                        {"text": reply["text"], "calls": reply["tool_calls"], "thinking": reply.get("thinking", "")})
            if not reply["tool_calls"]:
                break
            messages.append({"role": "tool", "results": results})
        summary = {"turns": turn, "tokens_in": tin, "tokens_out": tout, "score": score, "quirks": quirks,
                   "error": error, "stopped": stopped, "seconds": round(time.time() - t_start, 2)}
        f.write(json.dumps({"type": "summary", "ts": time.time(), **summary,
                            "files_after": _files(sandbox.workspace)}, ensure_ascii=False) + "\n")
    return summary
