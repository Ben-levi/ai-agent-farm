"""Live state for the dashboard: one small JSON file per running process in live/<pid>.json.

The dashboard polls these files, so it never has to parse big traces. Writes are throttled and atomic.
Everything here is best-effort: a failure to write live state must never stop an experiment.
"""
import json
import os
import threading
import time
from pathlib import Path

from agent.pricing import cost

ROOT = Path(__file__).resolve().parent.parent
LIVE_DIR = ROOT / "live"
KEEP_SERIES = 200


class LiveState:
    def __init__(self, kind="run"):
        self.pid = os.getpid()
        self.kind = kind
        self.started = time.time()
        self.runs = {}
        self.budget = None
        self.finished = False
        self._lock = threading.RLock()
        self._last = 0.0
        try:
            LIVE_DIR.mkdir(exist_ok=True)
            for old in LIVE_DIR.glob("[0-9]*.json"):
                if time.time() - old.stat().st_mtime > 86400:
                    old.unlink(missing_ok=True)
        except OSError:
            pass
        self.path = LIVE_DIR / f"{self.pid}.json"

    def run_start(self, run_id, **meta):
        with self._lock:
            self.runs[run_id] = {"run_id": run_id, "status": "running", "turn": 0, "score": None, "series": [],
                                 "tokens_in": 0, "tokens_out": 0, "cost": 0.0, "last_text": "", "last_action": "",
                                 "started": time.time(), "updated": time.time(), **meta}
        self.flush(True)

    def run_update(self, run_id, **fields):
        with self._lock:
            r = self.runs.get(run_id)
            if r is not None:
                r.update(fields, updated=time.time())
        self.flush()

    def step(self, run_id, turn, score, usage, info=None):
        with self._lock:
            r = self.runs.get(run_id)
            if r is None:
                return
            r["turn"] = turn
            r["score"] = score
            r["tokens_in"] += usage["in"]
            r["tokens_out"] += usage["out"]
            c = cost(r.get("provider", ""), r.get("model", ""), r["tokens_in"], r["tokens_out"])
            r["cost"] = c
            r["series"] = (r["series"] + [[turn, score]])[-KEEP_SERIES:]
            if info:
                if info.get("text"):
                    r["last_text"] = info["text"][:240]
                if info.get("thinking"):
                    r["last_thinking"] = info["thinking"][:240]
                calls = info.get("calls") or []
                if calls:
                    c0 = calls[-1]
                    arg = c0["input"].get("command") or c0["input"].get("path") or json.dumps(c0["input"])
                    r["last_action"] = f"{c0['name']}: {arg}"[:240]
            r["updated"] = time.time()
        self.flush()

    def run_end(self, run_id, summary):
        with self._lock:
            r = self.runs.get(run_id)
            if r is None:
                return
            if summary.get("error"):
                r["status"], r["error"] = "error", str(summary["error"])[:200]
            elif r.get("finish") is not None:
                r["status"] = "finished"
            elif summary.get("stopped"):
                r["status"], r["stopped"] = "stopped", summary["stopped"]
            else:
                r["status"] = "done"
            if summary.get("score") is not None:
                r["score"] = summary["score"]
            r["updated"] = time.time()
        self.flush(True)

    def set_budget(self, **b):
        with self._lock:
            self.budget = b
        self.flush()

    def close(self):
        self.finished = True
        self.flush(True)

    def flush(self, force=False):
        now = time.time()
        with self._lock:
            if not force and now - self._last < 0.4:
                return
            self._last = now
            doc = {"pid": self.pid, "kind": self.kind, "started": self.started, "updated": now,
                   "finished": self.finished, "budget": self.budget, "runs": list(self.runs.values())}
            try:
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8", newline="\n")
                os.replace(tmp, self.path)
            except OSError:
                pass


_live = None
_guard = threading.Lock()


def get(kind="run") -> LiveState:
    global _live
    with _guard:
        if _live is None:
            _live = LiveState(kind)
        return _live
