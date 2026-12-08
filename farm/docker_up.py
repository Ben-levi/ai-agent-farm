"""Make sure the Docker engine is up. On Windows, start Docker Desktop and get it past its stale-socket crash.

On some Windows builds Docker Desktop refuses to start with an error like
    initializing Secrets Engine: listening on unix://...\\docker-secrets-engine\\engine.sock:
    remove ...\\engine.sock: The file cannot be accessed by the system.
Every Docker session leaves AF_UNIX socket files behind. On the affected builds nothing can open or delete them
afterwards (Windows error 1920), and Docker gives up when it cannot clear them. Renaming the folder that holds
them never opens the files, so that still works. Before starting Docker Desktop this deletes the leftover sockets it
can and moves any folder it cannot clean aside as <name>.stale-<timestamp>. It touches only those two folders, and
nothing at all while Docker Desktop is running. The .stale-* folders are a few bytes each and can be deleted once
a Windows or Docker update fixes the bug.

Usage:  python -m farm.docker_up             start Docker Desktop if the engine is down, then wait for it
        python -m farm.docker_up --check     only say whether the engine is up (exit code 0 = up)
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

IO_REPARSE_TAG_AF_UNIX = 0x80000023
DESKTOP_PROCESSES = ("docker desktop.exe", "com.docker.backend.exe")


def engine_up(timeout=20):
    """True when `docker info` reaches a running engine."""
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=timeout).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _local(local=None):
    return Path(local or os.environ.get("LOCALAPPDATA", ""))


def socket_dirs(local=None):
    """The folders where Docker Desktop keeps its AF_UNIX sockets on Windows."""
    base = _local(local)
    return [base / "Docker" / "run", base / "docker-secrets-engine"]


def is_socket(entry):
    """An AF_UNIX socket file, judged from the directory listing alone (opening the file is what fails)."""
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return False
    return getattr(st, "st_reparse_tag", 0) == IO_REPARSE_TAG_AF_UNIX


def clear_stale_sockets(dirs, remove=os.remove, socket_test=is_socket, stamp=None):
    """Delete leftover socket files; move a folder aside when Windows will not let them go.
    Returns what was done, one line per action. Call only while Docker Desktop is not running."""
    stamp = stamp or time.strftime("%Y%m%d-%H%M%S")
    actions = []
    for d in dirs:
        if not d.is_dir():
            continue
        with os.scandir(d) as it:
            sockets = [e for e in it if socket_test(e)]
        stuck = 0
        for e in sockets:
            try:
                remove(e.path)
                actions.append(f"deleted {d.name}/{e.name}")
            except OSError:
                stuck += 1
        if stuck:
            target = d.with_name(f"{d.name}.stale-{stamp}")
            d.rename(target)
            actions.append(f"moved {d.name} aside as {target.name} ({stuck} socket file(s) Windows cannot delete)")
    return actions


def desktop_running():
    """True if a Docker Desktop process is alive. When that cannot be told, says True so nothing gets moved."""
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return True
    text = out.decode("utf-8", "replace").lower()
    return any(f'"{name}"' in text for name in DESKTOP_PROCESSES)


def desktop_exe():
    for base in (os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles"), r"C:\Program Files"):
        if base:
            exe = Path(base) / "Docker" / "Docker" / "Docker Desktop.exe"
            if exe.exists():
                return exe
    return None


def _description(node):
    """The first "description" in Docker's nested backend.error.json, which holds the actual cause."""
    if isinstance(node, dict):
        if isinstance(node.get("description"), str):
            return node["description"]
        for value in node.values():
            found = _description(value)
            if found:
                return found
    return None


def last_crash(since, local=None):
    """The error Docker Desktop's backend wrote if it crashed at or after `since` (epoch seconds), else None."""
    f = _local(local) / "Docker" / "backend.error.json"
    try:
        if f.stat().st_mtime < since:
            return None
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return text[:300]
    return _description(data) or str(data.get("message", ""))[:300] or "unknown error"


def wait_for_engine(timeout, since=None, local=None, poll=3.0):
    """Wait until the engine answers. Returns (True, None), or (False, why) on a crash or a timeout."""
    deadline = time.time() + timeout
    while True:
        if engine_up():
            return True, None
        crash = last_crash(since, local) if since is not None else None
        if crash:
            return False, crash
        if time.time() >= deadline:
            return False, f"no engine after {timeout:.0f}s"
        time.sleep(poll)


def ensure(wait=240, log=print, windows=None, local=None):
    """Return True once the Docker engine is up, starting Docker Desktop on Windows when it is not running."""
    if engine_up():
        return True
    windows = (os.name == "nt") if windows is None else windows
    if not windows:
        log("The Docker engine is not running. Start it (for example: sudo systemctl start docker) and try again.")
        return False
    if desktop_running():
        log("Docker Desktop is running but its engine is not up yet; waiting...")
        ok, why = wait_for_engine(wait, local=local)
        if not ok:
            recent = last_crash(time.time() - 1800, local)
            log("Docker Desktop did not come up" + (f": {recent}" if recent else f" ({why})"))
            log("If it shows an error, choose Quit there (or quit it from the tray icon), then run: python -m farm.docker_up")
        return ok
    for action in clear_stale_sockets(socket_dirs(local)):
        log("  " + action)
    exe = desktop_exe()
    if not exe:
        log("Docker Desktop is not installed in the usual place; start it by hand.")
        return False
    started = time.time()
    os.startfile(str(exe))  # same as clicking its icon; Windows only
    log("starting Docker Desktop...")
    ok, why = wait_for_engine(wait, since=started, local=local)
    log(f"Docker engine is up ({time.time() - started:.0f}s)" if ok else f"Docker Desktop did not come up: {why}")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only report whether the engine is up")
    ap.add_argument("--wait", type=float, default=240, help="seconds to wait for the engine (default 240)")
    a = ap.parse_args()
    if a.check:
        up = engine_up()
        print("Docker engine is up" if up else "Docker engine is down")
        return 0 if up else 1
    return 0 if ensure(wait=a.wait) else 1


if __name__ == "__main__":
    sys.exit(main())
