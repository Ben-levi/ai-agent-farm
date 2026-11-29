"""Synthetic CRM: remove duplicate customers, keeping the most recently updated record per email.
Score = correct rows kept / max(expected rows, rows written), so extras and omissions both cost."""
import csv
import io
import random
from datetime import date, timedelta
from pathlib import Path

from ._util import load_answer, names, put, read, save_answer

NAME = "crm_dedupe"
PARTIAL = True
HEADER = ["id", "name", "email", "phone", "updated"]


def _rows_to_csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(HEADER)
    w.writerows(rows)
    return buf.getvalue()


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    start = date(2025, 1, 1)
    base = []
    for i, (f, l) in enumerate(names(rng, 30), 1):
        base.append([f"c{i:03d}", f"{f} {l}", f"{f}.{l}@example.com".lower(),
                     f"05{rng.randint(0, 9)}-{rng.randint(1000000, 9999999)}",
                     (start + timedelta(days=rng.randint(0, 300))).isoformat()])
    rows = [r[:] for r in base]
    for j, src in enumerate(rng.sample(base, 10), 31):
        email = rng.choice([src[2].upper(), f"  {src[2]} ", src[2].capitalize()])
        old = date.fromisoformat(src[4])
        delta = rng.choice([-1, 1]) * rng.randint(5, 60)
        rows.append([f"c{j:03d}", src[1], email, src[3], (old + timedelta(days=delta)).isoformat()])
    rng.shuffle(rows)
    best = {}
    for r in rows:
        key = r[2].strip().lower()
        if key not in best or r[4] > best[key][4]:
            best[key] = r
    put(workspace / "customers.csv", _rows_to_csv(rows))
    save_answer(workspace, {"keep_ids": sorted(r[0] for r in best.values()), "rows": best})
    return ("customers.csv is a customer list with duplicate people: the same email can appear more than once "
            "with different capitalization or extra spaces, and each duplicate has a different id and 'updated' date. "
            "Write deduped.csv with the same header and exactly one row per email (compare emails ignoring case and "
            "surrounding spaces). Keep the full, unchanged row of the most recently updated record.")


def check(workspace: Path) -> float:
    ws = Path(workspace)
    text = read(ws / "deduped.csv")
    if text is None:
        return 0.0
    exp = set(load_answer(ws)["keep_ids"])
    try:
        got = [r["id"] for r in csv.DictReader(io.StringIO(text))]
    except (csv.Error, KeyError):
        return 0.0
    if not got:
        return 0.0
    return round(len(exp & set(got)) / max(len(exp), len(got)), 4)


def solve(workspace: Path, frac: float = 1.0):
    ws = Path(workspace)
    a = load_answer(ws)
    rows = list(a["rows"].values())
    put(ws / "deduped.csv", _rows_to_csv(rows[: int(len(rows) * frac)] if frac < 1 else rows))
