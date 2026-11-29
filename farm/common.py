"""Shared pieces for the runner, referee and season: paths, env loading, budget meter, kill switch."""
import hashlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

from agent.pricing import cost
from farm import live_state

ROOT = Path(__file__).resolve().parent.parent
STOP_FILE = ROOT / "STOP"


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip())


SEED_SPLITS = {"dev": "1-20", "test": "101-120"}  # tune on dev, report on test, never tune on test


def parse_seeds(text: str):
    """'1-3' -> [1,2,3]; '1,4,9' -> [1,4,9]; 'dev' -> 1-20; 'test' -> 101-120 (held out)."""
    out = []
    for part in text.split(","):
        part = SEED_SPLITS.get(part.strip(), part)
        if "-" in part:
            a, b = part.split("-")
            out += range(int(a), int(b) + 1)
        elif part.strip():
            out.append(int(part))
    return out


_git = {}


def git_rev():
    """Short commit of the project, '+dirty' if files changed, 'no-commits' for a fresh repo, None if not a repo."""
    if "v" not in _git:
        try:
            run = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, timeout=10)
            rev = run("rev-parse", "--short", "HEAD")
            if rev.returncode != 0:
                _git["v"] = "no-commits" if run("rev-parse", "--git-dir").returncode == 0 else None
            else:
                _git["v"] = rev.stdout.strip() + ("+dirty" if run("status", "--porcelain").stdout.strip() else "")
        except (OSError, subprocess.SubprocessError):
            _git["v"] = None
    return _git["v"]


def config_hash(model, harness_cfg, system):
    """Short fingerprint of everything that defines a contestant, so runs can be grouped and audited."""
    blob = json.dumps([model, harness_cfg, system], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:10]


class Budget:
    """Running spend across every run in a job batch. Trips the stop event when a cap is hit."""

    def __init__(self, max_usd=None, max_tokens=None, stop: threading.Event = None):
        self.max_usd, self.max_tokens, self.stop = max_usd, max_tokens, stop
        self.usd = 0.0
        self.tokens = 0
        self.unpriced = set()
        self.tripped = None
        self._lock = threading.Lock()

    def add(self, provider, model, usage):
        with self._lock:
            self.tokens += usage["in"] + usage["out"]
            c = cost(provider, model, usage["in"], usage["out"])
            if c is None:
                self.unpriced.add(model)
            else:
                self.usd += c
            if not self.tripped:
                if self.max_usd is not None and self.usd >= self.max_usd:
                    self.tripped = f"budget: ${self.usd:.4f} reached cap ${self.max_usd}"
                elif self.max_tokens is not None and self.tokens >= self.max_tokens:
                    self.tripped = f"budget: {self.tokens} tokens reached cap {self.max_tokens}"
                if self.tripped and self.stop is not None:
                    self.stop.set()
            live_state.get().set_budget(usd=round(self.usd, 6), tokens=self.tokens, max_usd=self.max_usd,
                                        max_tokens=self.max_tokens, tripped=self.tripped)

    def line(self):
        extra = f" (no price for {', '.join(sorted(self.unpriced))})" if self.unpriced else ""
        return f"spent ${self.usd:.4f}, {self.tokens:,} tokens{extra}"


class KillSwitch:
    """A shared stop event. It trips on Ctrl-C (caller sets it) or when a file named STOP appears in the project root."""

    def __init__(self):
        self.event = threading.Event()
        STOP_FILE.unlink(missing_ok=True)  # clear a stale file from an earlier run
        self._done = threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        while not self._done.is_set():
            if STOP_FILE.exists():
                print("\n[kill switch] STOP file found, ending runs after their current turn")
                self.event.set()
                return
            time.sleep(0.5)

    def close(self):
        self._done.set()
        STOP_FILE.unlink(missing_ok=True)
