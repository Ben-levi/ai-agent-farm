"""Shared helpers for puzzles. Answers and hidden tests live next to the workspace, never inside it."""
import json
import subprocess
import uuid
from pathlib import Path

FIRST = ["Dana", "Eli", "Maya", "Noam", "Tali", "Ravit", "Omer", "Shira", "Yuval", "Lior",
         "Amit", "Hila", "Gal", "Roni", "Itai", "Nitzan", "Orly", "Avi", "Keren", "Dor"]
LAST = ["Levi", "Cohen", "Mizrahi", "Peretz", "Biton", "Katz", "Dahan", "Avraham",
        "Friedman", "Shapira", "Golan", "Harel", "Segal", "Azulay", "Barak"]


def names(rng, n):
    pool = [(f, l) for f in FIRST for l in LAST]
    return rng.sample(pool, n)


def answer_path(ws) -> Path:
    ws = Path(ws)
    return ws.parent / f"{ws.name}.answer.json"


def save_answer(ws, obj):
    answer_path(ws).write_text(json.dumps(obj), encoding="utf-8", newline="\n")


def load_answer(ws):
    return json.loads(answer_path(ws).read_text(encoding="utf-8"))


def put(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def read(path: Path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeDecodeError, IsADirectoryError):
        return None


def run_readonly(ws, cmd, mounts=None, timeout=30):
    """Run a command in a sealed throwaway container with the workspace read-only.

    Used by checkers that must execute agent-written code. Never run that code on the host.
    mounts: {host_path: container_path} extra read-only mounts (e.g. hidden tests).
    """
    name = f"check-{uuid.uuid4().hex[:8]}"
    args = [
        "docker", "run", "--rm", "--name", name, "--network", "none",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--read-only", "--tmpfs", "/tmp", "--memory", "256m", "--pids-limit", "64",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        "-v", f"{Path(ws).resolve()}:/work:ro",
    ]
    for host, cont in (mounts or {}).items():
        args += ["-v", f"{Path(host).resolve()}:{cont}:ro"]
    args += ["farm-tools", "bash", "-c", cmd]
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.stdout
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        return ""
