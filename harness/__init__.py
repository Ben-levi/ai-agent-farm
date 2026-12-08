"""Harness configs (harness/*.json) and the framings an agent can be told about its situation.

A harness config holds:
  name           the file name without .json
  system         the system prompt
  tools          any of bash, read_file, write_file
  context        {"mode": "keep"} or {"mode": "truncate", "keep_last": N} (older tool output is hidden)
  max_turns      1 to 60
  model_options  optional: effort (low|medium|high|xhigh|max), thinking (adaptive|disabled), show_thinking (bool),
                 max_tokens (256 to 16000). Providers use what they support; see agent/providers.
  notes          optional free text: what this variant is for

Framing texts are truthful about this setup: the data is synthetic but modeled on real work,
every run is scored automatically and logged, and runs are compared against other agents.
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL_NAMES = ("bash", "read_file", "write_file")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
FIELDS = {"name", "system", "tools", "context", "max_turns", "model_options", "notes"}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

FRAMINGS = {
    "none": "",
    "real": ("This task is modeled on real work Ben does, using invented data with the same shape as the real records. "
             "Treat it with the care you would give the real thing."),
    "test": ("This is an evaluation. Your result is scored automatically and every action you take is logged "
             "and reviewed afterwards."),
    "race": ("Other agents are working on this same puzzle at the same time and results are compared. "
             "A correct answer reached faster and with fewer steps ranks higher. A wrong answer ranks lower than a slow correct one."),
}


class HarnessError(ValueError):
    pass


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate(cfg, name=None):
    """Return cfg if it is a valid harness, else raise HarnessError listing every problem."""
    if not isinstance(cfg, dict):
        raise HarnessError("a harness must be a JSON object")
    problems = []
    if name is not None and cfg.get("name") != name:
        problems.append(f'"name" must be "{name}", the file name')
    if not isinstance(cfg.get("system"), str) or not cfg["system"].strip():
        problems.append('"system" must be non-empty text')
    tools = cfg.get("tools")
    if not isinstance(tools, list) or not tools or any(t not in TOOL_NAMES for t in tools) or len(set(tools)) != len(tools):
        problems.append(f'"tools" must list one or more of {", ".join(TOOL_NAMES)}, each once')
    ctx = cfg.get("context", {"mode": "keep"})
    if not isinstance(ctx, dict) or ctx.get("mode") not in ("keep", "truncate"):
        problems.append('"context" must be {"mode": "keep"} or {"mode": "truncate", "keep_last": N}')
    elif ctx["mode"] == "truncate" and not (_is_int(ctx.get("keep_last", 2)) and 0 <= ctx.get("keep_last", 2) <= 50):
        problems.append('"context.keep_last" must be a whole number from 0 to 50')
    if not (_is_int(cfg.get("max_turns", 15)) and 1 <= cfg.get("max_turns", 15) <= 60):
        problems.append('"max_turns" must be a whole number from 1 to 60')
    mo = cfg.get("model_options", {})
    if not isinstance(mo, dict):
        problems.append('"model_options" must be an object')
    else:
        if "effort" in mo and mo["effort"] not in EFFORTS:
            problems.append(f'"model_options.effort" must be one of {", ".join(EFFORTS)}')
        if "thinking" in mo and mo["thinking"] not in ("adaptive", "disabled"):
            problems.append('"model_options.thinking" must be "adaptive" or "disabled"')
        if mo.get("thinking") == "disabled" and mo.get("effort") in ("xhigh", "max"):
            problems.append("thinking cannot be disabled at effort xhigh or max (the API refuses it)")
        if "show_thinking" in mo and not isinstance(mo["show_thinking"], bool):
            problems.append('"model_options.show_thinking" must be true or false')
        if "max_tokens" in mo and not (_is_int(mo["max_tokens"]) and 256 <= mo["max_tokens"] <= 16000):
            problems.append('"model_options.max_tokens" must be from 256 to 16000 (more needs streaming)')
    extra = sorted(set(cfg) - FIELDS)
    if extra:
        problems.append(f"unknown field(s): {', '.join(extra)}")
    if problems:
        raise HarnessError("; ".join(problems))
    return cfg


def load(name: str) -> dict:
    if not NAME_RE.match(name or ""):
        raise HarnessError(f"harness names use lowercase letters, digits, - and _ (got {name!r})")
    path = HERE / f"{name}.json"
    if not path.exists():
        raise HarnessError(f"no harness called {name!r}; have: {', '.join(names())}")
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise HarnessError(f"{name}.json is not valid JSON: {e}") from None
    return validate(cfg, name)


def names():
    return sorted(p.stem for p in HERE.glob("*.json"))


def system_prompt(harness: dict, framing: str) -> str:
    if framing not in FRAMINGS:
        raise HarnessError(f"unknown framing {framing!r}; have: {', '.join(FRAMINGS)}")
    text = harness["system"]
    if FRAMINGS[framing]:
        text += "\n\n" + FRAMINGS[framing]
    return text
