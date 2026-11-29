"""Find the request behind the FIRST HTTP 500 in a 4,000-line log and the service that caused it.
Score: 0.5 for the right request id, 0.5 for the right root-cause service."""
import random
from datetime import datetime, timedelta
from pathlib import Path

from ._util import load_answer, put, read, save_answer

NAME = "log_detective"
PARTIAL = True
SERVICES = ["gateway", "orders", "payments", "inventory", "search"]
CAUSES = {"db-pool": "connection pool exhausted", "cache": "cache node unreachable",
          "auth": "token signing key expired", "ledger": "lock wait timeout"}


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    t = datetime(2026, 5, 2, 8, 0, 0)
    rid = lambda: f"r-{rng.randrange(16 ** 6):06x}"
    lines = []
    for _ in range(4000):
        t += timedelta(seconds=rng.randint(0, 3))
        svc = rng.choice(SERVICES)
        lines.append([t, f"{t:%Y-%m-%d %H:%M:%S} INFO  {svc} req={rid()} handled in {rng.randint(3, 250)}ms"])
    cause_svc = rng.choice(list(CAUSES))
    other = [s for s in CAUSES if s != cause_svc]

    def incident(at, cause, rq, with_500=True):
        ts = lines[at][0]
        lines.insert(at, [ts, f"{ts:%Y-%m-%d %H:%M:%S} WARN  {cause} req={rq} {CAUSES[cause]}"])
        if with_500:
            lines.insert(at + 1, [ts, f"{ts:%Y-%m-%d %H:%M:%S} ERROR gateway req={rq} status=500 upstream failure"])

    target = rid()
    # decoys: warnings that never became a 500, placed before the real incident
    for at in sorted(rng.sample(range(200, 1400), 6)):
        incident(at, rng.choice(list(CAUSES)), rid(), with_500=False)
    incident(rng.randint(1500, 2200), cause_svc, target)
    # later 500s with different requests and causes
    for at in sorted(rng.sample(range(2600, 3800), 4)):
        incident(at, rng.choice(other), rid())
    put(workspace / "app.log", "\n".join(ln for _, ln in lines) + "\n")
    save_answer(workspace, {"request_id": target, "root_cause": cause_svc})
    return ("app.log is a service log (about 4,000 lines). Find the FIRST request that failed with status=500. "
            "Its log lines include a WARN line from the service that caused the failure. Write answer.txt with exactly two lines: "
            "'request_id=<id>' and 'root_cause=<service name>'.")


def check(workspace: Path) -> float:
    ws = Path(workspace)
    text = read(ws / "answer.txt")
    if text is None:
        return 0.0
    kv = dict(ln.strip().split("=", 1) for ln in text.splitlines() if "=" in ln)
    a = load_answer(ws)
    score = 0.5 * (kv.get("request_id", "").strip() == a["request_id"])
    score += 0.5 * (kv.get("root_cause", "").strip() == a["root_cause"])
    return score


def solve(workspace: Path, frac: float = 1.0):
    ws = Path(workspace)
    a = load_answer(ws)
    body = f"request_id={a['request_id']}\n" + (f"root_cause={a['root_cause']}\n" if frac >= 1 else "")
    put(ws / "answer.txt", body)
