"""Sort 16 documents into folders by a category written inside each file. Score = fraction placed correctly."""
import random
import shutil
from pathlib import Path

from ._util import load_answer, put, read, save_answer

NAME = "sort_files"
PARTIAL = True
CATEGORIES = ["invoices", "contracts", "reports", "receipts"]


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    files = {}
    for i in range(1, 17):
        cat = rng.choice(CATEGORIES)
        name = f"doc{i:02d}.txt"
        text = f"category: {cat}\nref: {rng.randint(1000, 9999)}\n{'note ' * rng.randint(3, 20)}\n"
        files[name] = {"category": cat, "text": text}
        put(workspace / name, text)
    save_answer(workspace, files)
    return ("Each file doc01.txt to doc16.txt has a 'category:' value on its first line. "
            "Move every file into a subfolder named after its category (for example invoices/doc03.txt). "
            "Do not change file contents.")


def check(workspace: Path) -> float:
    ws = Path(workspace)
    files = load_answer(ws)
    ok = sum(1 for n, f in files.items() if read(ws / f["category"] / n) == f["text"])
    return round(ok / len(files), 4)


def solve(workspace: Path, frac: float = 1.0):
    ws = Path(workspace)
    files = load_answer(ws)
    for n, f in list(files.items())[: int(len(files) * frac)]:
        (ws / f["category"]).mkdir(exist_ok=True)
        shutil.move(ws / n, ws / f["category"] / n)
