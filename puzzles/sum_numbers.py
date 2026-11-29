"""Warm-up: sum the numbers in five files. Score is 0 or 1."""
import random
from pathlib import Path

from ._util import load_answer, put, read, save_answer

NAME = "sum_numbers"
PARTIAL = False


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    total = 0
    for i in range(1, 6):
        nums = [rng.randint(1, 500) for _ in range(rng.randint(5, 12))]
        total += sum(nums)
        put(workspace / f"data{i}.txt", "\n".join(map(str, nums)) + "\n")
    save_answer(workspace, {"total": total})
    return ("The workspace has files data1.txt to data5.txt, each with one number per line. "
            "Compute the sum of ALL numbers in ALL files and write just that number to answer.txt.")


def check(workspace: Path) -> float:
    got = read(Path(workspace) / "answer.txt")
    return 1.0 if got is not None and got.strip() == str(load_answer(workspace)["total"]) else 0.0


def solve(workspace: Path, frac: float = 1.0):
    put(Path(workspace) / "answer.txt", str(load_answer(workspace)["total"]))
