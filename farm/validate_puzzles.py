"""Prove every puzzle's generator and checker are sound before any model sees them.

For each puzzle and seed it checks: untouched workspace scores 0, the same seed regenerates identical
files, the oracle solution scores 1, and (for partial-credit puzzles) half a solution scores strictly between.

Usage:  python -m farm.validate_puzzles
"""
import hashlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import puzzles
from puzzles._codecheck import CheckerUnavailable

SEEDS = [1, 2, 3]


def digest(ws: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(ws.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(ws)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def main() -> int:
    bad = 0
    for name in puzzles.ALL:
        pz = puzzles.get(name)
        try:
            problems = check_puzzle(pz)
        except CheckerUnavailable as e:
            print(f"SKIP  {name}")
            print(f"      {e}")
            bad += 1
            continue
        print(f"{'FAIL' if problems else 'PASS'}  {name}")
        for p in problems:
            print(f"      {p}")
        bad += bool(problems)
    return 1 if bad else 0


def check_puzzle(pz):
    problems = []
    for seed in SEEDS:
        with tempfile.TemporaryDirectory() as tmp:
                a, b, c, d = (Path(tmp) / x for x in "abcd")
                pz.generate(seed, a)
                pz.generate(seed, b)
                if digest(a) != digest(b):
                    problems.append(f"seed {seed}: not deterministic")
                s0 = pz.check(a)
                if getattr(pz, "HAS_BASELINE", False):
                    if not 0 < s0 < 1:
                        problems.append(f"seed {seed}: baseline should be strictly between 0 and 1, got {s0}")
                elif s0 != 0:
                    problems.append(f"seed {seed}: untouched workspace scores {s0}")
                pz.solve(a)
                s1 = pz.check(a)
                if s1 != 1:
                    problems.append(f"seed {seed}: oracle scores {s1}")
                if pz.PARTIAL:
                    pz.generate(seed, c)
                    pz.solve(c, 0.5)
                    sh = pz.check(c)
                    if not 0 < sh < 1:
                        problems.append(f"seed {seed}: half solution scores {sh}")
    return problems


if __name__ == "__main__":
    sys.exit(main())
