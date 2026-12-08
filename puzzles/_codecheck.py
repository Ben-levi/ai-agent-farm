"""Grade agent-written Python without letting it see, or forge, the expected answers.

The sandboxed child process receives only the calls to make (function name and arguments), runs them against
the agent's module, and prints the results. The host compares them with the expected values, which never enter
the container. A forged result line only helps an agent that already knows the right answers, and more than one
result line voids the grade.
"""
import json
import secrets
import subprocess
import sys
import uuid
from pathlib import Path

CHILD = r'''
import json, sys, types
sys.dont_write_bytecode = True
req = json.loads(sys.stdin.read())
sys.path.insert(0, req["path"])
def emit(obj):
    sys.stdout.write("\n" + req["nonce"] + json.dumps(obj) + "\n")
    sys.stdout.flush()
try:
    # compile the module from its source text: a cached .pyc (stale, or planted) must never be what gets graded
    name = req["module"]
    filename = req["path"].rstrip("/\\") + "/" + name + ".py"
    with open(filename, encoding="utf-8") as fh:
        src = fh.read()
    mod = types.ModuleType(name)
    mod.__file__ = filename
    sys.modules[name] = mod
    exec(compile(src, filename, "exec"), mod.__dict__)
except BaseException as e:
    emit({"import_error": type(e).__name__})
    raise SystemExit(0)
out = []
for c in req["cases"]:
    try:
        v = getattr(mod, c["fn"])(*c["args"])
        out.append({"value": json.loads(json.dumps(v, default=repr))})
    except BaseException as e:
        out.append({"error": type(e).__name__})
emit(out)
'''


class CheckerUnavailable(RuntimeError):
    """Grading needs Docker, and Docker is not answering. Better to say so than to report a score of 0."""


_docker_ok = {"at": 0.0, "ok": False}


def docker_ready():
    import time
    if time.time() - _docker_ok["at"] > 60:
        try:
            ok = subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        _docker_ok.update(at=time.time(), ok=ok)
    return _docker_ok["ok"]


def docker_runner(ws: Path, request: bytes, timeout: int):
    """Run CHILD in a sealed throwaway container with the workspace mounted read-only. Returns stdout."""
    from agent.sandbox import IMAGE, run_capped
    if not docker_ready():
        raise CheckerUnavailable("this puzzle is graded in a container, and Docker is not running")
    name = f"check-{uuid.uuid4().hex[:8]}"
    args = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--read-only", "--tmpfs", "/tmp", "--memory", "256m",
            "--pids-limit", "64", "-e", "PYTHONDONTWRITEBYTECODE=1", "-v", f"{Path(ws).resolve()}:/work:ro",
            IMAGE, "python", "-c", CHILD]
    try:
        code, out, _, _ = run_capped(args, input_bytes=request, timeout=timeout, cap=200_000)
    except OSError:
        return ""
    if code is None:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    return out


def local_runner(ws: Path, request: bytes, timeout: int):
    """For tests only: runs CHILD on this machine. Never use it on code an agent wrote."""
    p = subprocess.run([sys.executable, "-I", "-B", "-c", CHILD], input=request, capture_output=True, timeout=timeout)
    return p.stdout.decode("utf-8", errors="replace")


def _same(got, want):
    if isinstance(want, bool) or isinstance(got, bool):
        return isinstance(got, bool) and isinstance(want, bool) and got == want
    return got == want


def run_cases(ws, module, cases, runner=None, timeout=30, container_path="/work"):
    """cases: [{"fn", "args", "expect"} or {"fn", "args", "raises": "ValueError"}]. Returns (passed, total)."""
    runner = runner or docker_runner
    nonce = "R" + secrets.token_hex(8) + ":"
    path = container_path if runner is docker_runner else str(Path(ws).resolve())
    request = json.dumps({"module": module, "path": path, "nonce": nonce,
                          "cases": [{"fn": c["fn"], "args": c["args"]} for c in cases]}).encode("utf-8")
    out = runner(ws, request, timeout)
    lines = [ln[len(nonce):] for ln in out.splitlines() if ln.startswith(nonce)]
    if len(lines) != 1:
        return 0, len(cases)
    try:
        got = json.loads(lines[0])
    except ValueError:
        return 0, len(cases)
    if not isinstance(got, list):
        return 0, len(cases)
    passed = 0
    for c, g in zip(cases, got):
        if not isinstance(g, dict):
            continue
        if "raises" in c:
            passed += g.get("error") == c["raises"]
        else:
            passed += "value" in g and _same(g["value"], json.loads(json.dumps(c["expect"])))
    return passed, len(cases)
