"""Long-horizon data puzzle: 30 daily order files with messy rows, find the SKUs that are short of stock.
Messiness: stray spaces and lowercase SKUs, repeated header lines, refund rows. The volume is the difficulty.
Score = exactly-correct (sku, deficit) rows over all rows either side wrote or expected."""
import csv
import io
import random
from datetime import date, timedelta
from pathlib import Path

from ._util import load_answer, put, read, save_answer

NAME = "inventory_audit"
PARTIAL = True


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    skus = [f"SKU-{i:03d}" for i in range(1, 26)]
    days = [date(2026, 5, 1) + timedelta(days=i) for i in range(30)]
    by_day = {d: [] for d in days}
    net = dict.fromkeys(skus, 0)
    for s in skus:
        for _ in range(rng.randint(8, 18)):
            d, q = rng.choice(days), rng.randint(1, 20)
            by_day[d].append((d.isoformat(), s, q, "sale"))
            net[s] += q
        for _ in range(rng.randint(0, 3)):
            d, q = rng.choice(days), rng.randint(1, 8)
            by_day[d].append((d.isoformat(), s, q, "refund"))
            net[s] -= q
    on_hand = {s: max(0, net[s] + rng.randint(-40, 40)) for s in skus}
    deficit = {s: net[s] - on_hand[s] for s in skus if net[s] > on_hand[s]}
    put(workspace / "stock.csv", "sku,on_hand\n" + "".join(f"{s},{on_hand[s]}\n" for s in skus))
    for i, d in enumerate(days):
        rows = by_day[d]
        rng.shuffle(rows)
        lines = ["date,sku,qty,type"]
        for r in rows:
            sku = rng.choice([r[1], r[1], r[1].lower(), f" {r[1]} "])
            lines.append(f"{r[0]},{sku},{r[2]},{r[3]}")
        if i % 7 == 3 and len(lines) > 3:
            lines.insert(len(lines) // 2, "date,sku,qty,type")
        put(workspace / "orders" / f"orders_{d.isoformat()}.csv", "\n".join(lines) + "\n")
    save_answer(workspace, {"deficit": deficit})
    return ("stock.csv lists units on hand per SKU. The orders/ folder has one CSV per day with columns date,sku,qty,type. "
            "type is 'sale' or 'refund'; a refund reduces the amount sold. SKU codes in the order files sometimes have stray spaces "
            "or lowercase letters, and some files repeat the header line in the middle. For each SKU, net sold = sales minus refunds "
            "across ALL files. Write shortfall.csv with header sku,deficit listing every SKU whose net sold is MORE than its units on hand, "
            "with deficit = net sold minus on hand. SKU codes in the output must be uppercase with no spaces.")


def _pairs(text):
    out = set()
    try:
        for r in csv.DictReader(io.StringIO(text)):
            out.add((r["sku"].strip().upper(), int(float(r["deficit"]))))
    except (csv.Error, KeyError, ValueError, TypeError):
        return None
    return out


def check(workspace: Path) -> float:
    text = read(Path(workspace) / "shortfall.csv")
    if text is None:
        return 0.0
    got = _pairs(text)
    if not got:
        return 0.0
    exp = set(load_answer(workspace)["deficit"].items())
    return round(len(got & exp) / len(got | exp), 4)


def solve(workspace: Path, frac: float = 1.0):
    d = list(load_answer(workspace)["deficit"].items())
    d = d[: int(len(d) * frac)] if frac < 1 else d
    put(Path(workspace) / "shortfall.csv", "sku,deficit\n" + "".join(f"{s},{v}\n" for s, v in d))
