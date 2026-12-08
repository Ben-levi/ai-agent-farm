"""Tool sandbox: one throwaway container per run, no network, one mounted workspace.

Every tool effect happens inside the container: commands, file reads and file writes. The host never opens a
path the agent chose. Commands are timed out inside the container (so a runaway process really dies), and
output is capped and decoded as UTF-8, so a flood of output or non-English text cannot hurt the host.
"""
import os
import subprocess
import threading
import uuid
from pathlib import Path

IMAGE = "farm-tools"
OUTPUT_CAP = 1_000_000  # bytes kept per stream; the rest is read and thrown away
FILE_CAP_KB = 204_800   # no single file written by a command may exceed 200 MB (bash ulimit -f, 1 KB units)


def run_capped(args, input_bytes=None, timeout=60, cap=OUTPUT_CAP):
    """Run a process with a wall-clock limit, keeping at most `cap` bytes of stdout and of stderr.

    Returns (exit_code or None if it had to be killed, stdout, stderr, truncated). Never raises for the
    process's own failures; raises FileNotFoundError if the program does not exist.
    """
    p = subprocess.Popen(args, stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    kept = {"out": bytearray(), "err": bytearray()}
    truncated = [False]

    def drain(stream, key):
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            room = cap - len(kept[key])
            if room > 0:
                kept[key] += chunk[:room]
            if len(chunk) > max(room, 0):
                truncated[0] = True

    def feed():
        try:
            p.stdin.write(input_bytes)
            p.stdin.close()
        except OSError:
            pass

    threads = [threading.Thread(target=drain, args=(p.stdout, "out"), daemon=True),
               threading.Thread(target=drain, args=(p.stderr, "err"), daemon=True)]
    if input_bytes is not None:
        threads.append(threading.Thread(target=feed, daemon=True))
    for t in threads:
        t.start()
    try:
        code = p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        code = None
    for t in threads:
        t.join(timeout=5)
    dec = lambda b: bytes(b).decode("utf-8", errors="replace")
    return code, dec(kept["out"]), dec(kept["err"]), truncated[0]


class SandboxError(RuntimeError):
    pass


class Sandbox:
    def __init__(self, workspace: Path, memory="512m", cpus="1", pids=128, image=IMAGE):
        self.workspace = Path(workspace).resolve()
        self.name = f"farm-{uuid.uuid4().hex[:8]}"
        self.image = image
        self.limits = ["--memory", memory, "--cpus", cpus, "--pids-limit", str(pids)]

    @staticmethod
    def _user():
        """On Linux and macOS, run as the host user so the agent can edit the workspace files the host created
        (Docker Desktop on Windows does not enforce file ownership). Never as root: then the image's own user."""
        if os.name == "posix" and os.getuid() != 0:
            return ["--user", f"{os.getuid()}:{os.getgid()}"]
        return []

    def start(self):
        self.workspace.mkdir(parents=True, exist_ok=True)
        cmd = [
            "docker", "run", "-d", "--name", self.name,
            "--network", "none",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp",
            *self._user(),
            *self.limits,
            "-v", f"{self.workspace}:/work",
            self.image,
        ]
        code, _, err, _ = run_capped(cmd, timeout=120)
        if code != 0:
            raise SandboxError(f"could not start the sandbox: {err.strip()[:300] or 'docker did not answer'}")
        return self

    def exec(self, command: str, timeout=30):
        """Run a shell command in /work.

        The `timeout` wrapper kills it inside the container, not just our client; `ulimit -f` caps the size of any
        file it writes (it cannot raise the cap again without root). Afterwards every process it left behind is
        killed, so nothing keeps running between tool calls.
        """
        wrapped = f"ulimit -f {FILE_CAP_KB}; {command}"
        args = ["docker", "exec", "-w", "/work", self.name, "timeout", "-k", "5", str(timeout), "bash", "-c", wrapped]
        code, out, err, truncated = run_capped(args, timeout=timeout + 20)
        self._reap()
        if code is None:
            return {"stdout": out, "stderr": err + f"\n[no reply from the sandbox within {timeout}s]", "exit_code": 124}
        if code == 124:
            err += f"\n[timed out after {timeout}s]"
        if truncated:
            err += f"\n[output over {OUTPUT_CAP:,} bytes was cut]"
        return {"stdout": out, "stderr": err, "exit_code": code}

    def _reap(self):
        # kill(-1) reaches every process of the sandbox user except the container's PID 1 and the caller itself
        try:
            run_capped(["docker", "exec", self.name, "sh", "-c", "kill -9 -1 2>/dev/null; exit 0"], timeout=20)
        except OSError:
            pass

    def read_file(self, path: str) -> str:
        code, out, err, _ = run_capped(["docker", "exec", "-w", "/work", self.name, "cat", "--", path], timeout=30)
        if code != 0:
            raise OSError(err.strip() or f"cannot read {path}")
        return out

    def write_file(self, path: str, content: str):
        script = 'mkdir -p -- "$(dirname -- "$1")" && cat > "$1"'
        code, _, err, _ = run_capped(["docker", "exec", "-i", "-w", "/work", self.name, "sh", "-c", script, "sh", path],
                                     input_bytes=content.encode("utf-8"), timeout=30)
        if code != 0:
            raise OSError(err.strip() or f"cannot write {path}")

    def stop(self):
        try:
            subprocess.run(["docker", "rm", "-f", self.name], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
