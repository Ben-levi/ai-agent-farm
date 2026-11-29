"""Tool sandbox: one throwaway container per run, no network, one mounted workspace."""
import subprocess
import uuid
from pathlib import Path

IMAGE = "farm-tools"


class Sandbox:
    def __init__(self, workspace: Path, memory="512m", cpus="1", pids=128):
        self.workspace = Path(workspace).resolve()
        self.name = f"farm-{uuid.uuid4().hex[:8]}"
        self.limits = ["--memory", memory, "--cpus", cpus, "--pids-limit", str(pids)]

    def start(self):
        self.workspace.mkdir(parents=True, exist_ok=True)
        cmd = [
            "docker", "run", "-d", "--name", self.name,
            "--network", "none",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp",
            *self.limits,
            "-v", f"{self.workspace}:/work",
            IMAGE,
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        return self

    def exec(self, command: str, timeout=30):
        try:
            p = subprocess.run(
                ["docker", "exec", self.name, "bash", "-c", command],
                capture_output=True, text=True, timeout=timeout,
            )
            return {"stdout": p.stdout, "stderr": p.stderr, "exit_code": p.returncode}
        except subprocess.TimeoutExpired:
            return {"stdout": "", "stderr": f"timed out after {timeout}s", "exit_code": 124}

    def stop(self):
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
