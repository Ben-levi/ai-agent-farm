"""Test doubles: a sandbox and a model that need neither Docker nor an API key, and an isolated farm folder."""
import contextlib
import tempfile
from pathlib import Path
from unittest import mock


class FakeSandbox:
    """Stands in for the Docker sandbox. Commands are recorded, not run; the file tools act on the temp workspace.
    Only ever used with text written by the tests themselves."""

    def __init__(self, workspace, **_):
        self.workspace = Path(workspace).resolve()
        self.name = "fake"
        self.limits = []
        self.commands = []

    def start(self):
        self.workspace.mkdir(parents=True, exist_ok=True)
        return self

    def exec(self, command, timeout=30):
        self.commands.append(command)
        return {"stdout": f"ran: {command}\n", "stderr": "", "exit_code": 0}

    def _path(self, path):
        return self.workspace / (path[len("/work/"):] if path.startswith("/work/") else path)

    def read_file(self, path):
        p = self._path(path)
        if not p.is_file():
            raise OSError(f"cat: {path}: No such file or directory")
        return p.read_text(encoding="utf-8")

    def write_file(self, path, content):
        p = self._path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="")

    def stop(self):
        pass

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


class Scripted:
    """A model that replies from a script: each item is a dict (text, thinking, calls, usage, quirks) or an exception."""
    name = "scripted"
    model = "scripted-1"

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, system, messages, tools):
        self.seen.append({"system": system, "messages": [dict(m) for m in messages], "tools": [t["name"] for t in tools]})
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return {"text": r.get("text", ""), "thinking": r.get("thinking", ""), "tool_calls": r.get("calls", []),
                "native": None, "stop_reason": "end", "usage": r.get("usage", {"in": 10, "out": 5}),
                "latency": 0.0, "quirks": r.get("quirks", []), "raw": {"scripted": True}}


def call(name, **args):
    call.n = getattr(call, "n", 0) + 1
    return {"id": f"c{call.n}", "name": name, "input": args}


@contextlib.contextmanager
def isolated_farm():
    """Point results, workspaces, live state and the STOP file at a temp folder for the test's duration."""
    from farm import common, live_state, runner
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with mock.patch.object(runner, "RESULTS", root / "results"), \
                mock.patch.object(runner, "WORKSPACES", root / "workspaces"), \
                mock.patch.object(live_state, "LIVE_DIR", root / "live"), \
                mock.patch.object(live_state, "_live", None), \
                mock.patch.object(common, "STOP_FILE", root / "STOP"):
            (root / "results").mkdir()
            yield root
