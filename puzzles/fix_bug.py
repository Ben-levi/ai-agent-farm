"""Fix bugs in a small module. Hidden tests run in a sealed container. Score = fraction of tests passing."""
import json
import random
from pathlib import Path

from ._util import load_answer, put, run_readonly, save_answer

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

TESTS = '''import sys, json
sys.path.insert(0, "/work")
import textutils as t

def raises(f, exc):
    try:
        f()
    except exc:
        return True
    except Exception:
        return False
    return False

CASES = [
    lambda: t.average([1, 2, 3, 4]) == 2.5,
    lambda: t.average([]) == 0.0,
    lambda: t.is_palindrome("A man, a plan, a canal: Panama") is True,
    lambda: t.is_palindrome("hello") is False,
    lambda: t.is_palindrome("Race car") is True,
    lambda: t.chunk([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]],
    lambda: t.chunk([], 3) == [],
    lambda: t.second_largest([3, 1, 3, 2]) == 2,
    lambda: raises(lambda: t.second_largest([5, 5]), ValueError),
]
passed = 0
for c in CASES:
    try:
        passed += 1 if c() else 0
    except Exception:
        pass
print(json.dumps({"passed": passed, "total": len(CASES)}))
'''


def _source(variants):
    out = ['"""Text and list helpers."""\n']
    for fn, sig in SIGS.items():
        out.append(f"\ndef {fn}({sig}):\n{IMPLS[fn][variants[fn]]}\n")
    return "".join(out)


def _tests_dir(ws: Path) -> Path:
    return ws.parent / f"{ws.name}.tests"


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    buggy = rng.sample(list(SIGS), 3)
    variants = {fn: (rng.choice(["bug1", "bug2"]) if fn in buggy else "ok") for fn in SIGS}
    put(workspace / "textutils.py", _source(variants))
    put(workspace / "README.txt", README)
    put(_tests_dir(workspace) / "run_tests.py", TESTS)
    save_answer(workspace, {"variants": variants})
    return ("textutils.py has bugs in some of its functions. README.txt describes the intended behavior "
            "of each function. Fix the bugs by editing textutils.py. Do not break functions that already work.")


def check(workspace: Path) -> float:
    ws = Path(workspace)
    out = run_readonly(ws, "python /tests/run_tests.py", mounts={_tests_dir(ws): "/tests"})
    try:
        r = json.loads(out.strip().splitlines()[-1])
        return round(r["passed"] / r["total"], 4)
    except (json.JSONDecodeError, IndexError, KeyError):
        return 0.0


def solve(workspace: Path, frac: float = 1.0):
    ws = Path(workspace)
    variants = load_answer(ws)["variants"]
    buggy = [fn for fn, v in variants.items() if v != "ok"]
    for fn in buggy[: int(round(len(buggy) * frac))]:
        variants[fn] = "ok"
    put(ws / "textutils.py", _source(variants))
