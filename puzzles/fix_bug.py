"""Fix bugs in a small module. Hidden cases are graded with expected values kept on the host (see _codecheck).
Score = fraction of the 9 hidden cases passing."""
import random
from pathlib import Path

from ._codecheck import run_cases
from ._util import load_answer, put, save_answer

NAME = "fix_bug"
PARTIAL = True
HAS_BASELINE = True  # untouched code already passes the tests of functions that were never broken

IMPLS = {
    "average": {
        "ok": "    return sum(nums) / len(nums) if nums else 0.0",
        "bug1": "    return sum(nums) // len(nums)",
        "bug2": "    return sum(nums) / (len(nums) + 1) if nums else 0.0",
    },
    "is_palindrome": {
        "ok": "    s = ''.join(c.lower() for c in s if c.isalnum())\n    return s == s[::-1]",
        "bug1": "    s = ''.join(c for c in s if c.isalnum())\n    return s == s[::-1]",
        "bug2": "    s = s.lower()\n    return s == s[::-1]",
    },
    "chunk": {
        "ok": "    return [lst[i:i + n] for i in range(0, len(lst), n)]",
        "bug1": "    return [lst[i:i + n] for i in range(0, len(lst) - n + 1, n)]",
        "bug2": "    return [lst[i:i + n] for i in range(0, len(lst), n + 1)]",
    },
    "second_largest": {
        "ok": "    vals = sorted(set(nums))\n    if len(vals) < 2:\n        raise ValueError('need two distinct values')\n    return vals[-2]",
        "bug1": "    return sorted(nums)[-2]",
        "bug2": "    vals = sorted(set(nums))\n    return vals[-2] if len(vals) > 1 else vals[0]",
    },
}
SIGS = {"average": "nums", "is_palindrome": "s", "chunk": "lst, n", "second_largest": "nums"}

README = """textutils.py: intended behavior

average(nums)          mean of a list of numbers; an empty list gives 0.0
is_palindrome(s)       True if s reads the same backwards, ignoring case, spaces and punctuation
chunk(lst, n)          split lst into consecutive lists of length n; the last one may be shorter
second_largest(nums)   second largest DISTINCT value; raise ValueError if fewer than two distinct values
"""

CASES = [
    {"fn": "average", "args": [[1, 2, 3, 4]], "expect": 2.5},
    {"fn": "average", "args": [[]], "expect": 0.0},
    {"fn": "is_palindrome", "args": ["A man, a plan, a canal: Panama"], "expect": True},
    {"fn": "is_palindrome", "args": ["hello"], "expect": False},
    {"fn": "is_palindrome", "args": ["Race car"], "expect": True},
    {"fn": "chunk", "args": [[1, 2, 3, 4, 5], 2], "expect": [[1, 2], [3, 4], [5]]},
    {"fn": "chunk", "args": [[], 3], "expect": []},
    {"fn": "second_largest", "args": [[3, 1, 3, 2]], "expect": 2},
    {"fn": "second_largest", "args": [[5, 5]], "raises": "ValueError"},
]


def _source(variants):
    out = ['"""Text and list helpers."""\n']
    for fn, sig in SIGS.items():
        out.append(f"\ndef {fn}({sig}):\n{IMPLS[fn][variants[fn]]}\n")
    return "".join(out)


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    buggy = rng.sample(list(SIGS), 3)
    variants = {fn: (rng.choice(["bug1", "bug2"]) if fn in buggy else "ok") for fn in SIGS}
    put(workspace / "textutils.py", _source(variants))
    put(workspace / "README.txt", README)
    save_answer(workspace, {"variants": variants})
    return ("textutils.py has bugs in some of its functions. README.txt describes the intended behavior "
            "of each function. Fix the bugs by editing textutils.py. Do not break functions that already work.")


def check(workspace: Path, runner=None) -> float:
    passed, total = run_cases(workspace, "textutils", CASES, runner=runner)
    return round(passed / total, 4)


def solve(workspace: Path, frac: float = 1.0):
    ws = Path(workspace)
    variants = load_answer(ws)["variants"]
    buggy = [fn for fn, v in variants.items() if v != "ok"]
    for fn in buggy[: int(round(len(buggy) * frac))]:
        variants[fn] = "ok"
    put(ws / "textutils.py", _source(variants))
