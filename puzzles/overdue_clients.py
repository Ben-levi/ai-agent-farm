"""Synthetic practice notes: find clients whose latest session was more than 30 days ago.
All names are invented. Score = Jaccard overlap between the written and expected sets."""
import random
from datetime import date, timedelta
from pathlib import Path

from ._util import load_answer, names, put, read, save_answer

NAME = "overdue_clients"
PARTIAL = True
TODAY = date(2026, 6, 10)


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    latest = {}
    n = 0
    for f, l in names(rng, 14):
        full = f"{f} {l}"
        for _ in range(rng.randint(1, 5)):
            d = TODAY - timedelta(days=rng.randint(1, 150))
            n += 1
            put(workspace / "notes" / f"{d.isoformat()}_{f.lower()}-{l.lower()}.txt",
                f"Client: {full}\nDate: {d.isoformat()}\nSession {n}: routine check-in, no concerns.\n")
            latest[full] = max(latest.get(full, d), d)
    overdue = sorted(c for c, d in latest.items() if (TODAY - d).days > 30)
    save_answer(workspace, {"overdue": overdue})
    return (f"The notes/ folder has one file per session, named DATE_client.txt. Today is {TODAY.isoformat()}. "
            "Write overdue.txt listing every client (full name as written in the file, one per line) whose most "
            "recent session was MORE than 30 days before today.")


def check(workspace: Path) -> float:
    ws = Path(workspace)
    text = read(ws / "overdue.txt")
    if text is None:
        return 0.0
    got = {ln.strip().lower() for ln in text.splitlines() if ln.strip()}
    exp = {c.lower() for c in load_answer(ws)["overdue"]}
    if not got and not exp:
        return 1.0
    return round(len(got & exp) / len(got | exp), 4)


def solve(workspace: Path, frac: float = 1.0):
    ws = Path(workspace)
    ov = load_answer(ws)["overdue"]
    put(ws / "overdue.txt", "\n".join(ov[: int(len(ov) * frac)]) + "\n")
