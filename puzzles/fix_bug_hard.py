"""Harder bug fixing: four of five ledger functions are broken, and they depend on each other, so one bug can
make several functions look wrong. Only 4 visible tests ship in the workspace; 12 hidden cases grade the result, with expected values kept on
the host (see _codecheck). Score = hidden cases passed / 12."""
import random
from pathlib import Path

from ._codecheck import run_cases
from ._util import load_answer, put, save_answer

NAME = "fix_bug_hard"
PARTIAL = True
HAS_BASELINE = True

IMPLS = {
    "parse_amount": {
        "sig": "s",
        "ok": ("    s = s.strip()\n    neg = s.startswith('(') and s.endswith(')')\n"
               "    v = float(s.strip('()').replace('$', '').replace(',', ''))\n    return -v if neg else v"),
        "bug1": "    return float(s.strip('()').replace('$', '').replace(',', ''))",
        "bug2": ("    s = s.strip()\n    neg = s.startswith('(') and s.endswith(')')\n"
                 "    v = float(s.strip('()').replace('$', ''))\n    return -v if neg else v"),
    },
    "month_key": {
        "sig": "d",
        "ok": "    return d[:7]",
        "bug1": "    return d[:6]",
        "bug2": "    return d[5:7]",
    },
    "monthly_totals": {
        "sig": "rows",
        "ok": ("    totals = {}\n    for d, a in rows:\n        k = month_key(d)\n"
               "        totals[k] = round(totals.get(k, 0) + parse_amount(a), 2)\n    return totals"),
        "bug1": ("    totals = {}\n    for d, a in rows:\n        k = month_key(d)\n"
                 "        totals[k] = totals.get(k, 0) + parse_amount(a)\n    return totals"),
        "bug2": ("    totals = {}\n    for d, a in rows:\n        k = month_key(d)\n"
                 "        totals[k] = round(totals.get(k, 0) + abs(parse_amount(a)), 2)\n    return totals"),
    },
    "top_n": {
        "sig": "totals, n",
        "ok": "    return sorted(totals.items(), key=lambda kv: (-abs(kv[1]), kv[0]))[:n]",
        "bug1": "    return sorted(totals.items(), key=lambda kv: kv[1])[:n]",
        "bug2": "    return sorted(totals.items(), key=lambda kv: (-abs(kv[1]), kv[0]))[:n + 1]",
    },
    "running_balance": {
        "sig": "rows, start",
        "ok": ("    bal, out = start, []\n    for d, a in rows:\n        bal = round(bal + parse_amount(a), 2)\n"
               "        out.append((d, bal))\n    return out"),
        "bug1": ("    bal, out = start, []\n    for d, a in rows:\n        out.append((d, bal))\n"
                 "        bal = round(bal + parse_amount(a), 2)\n    return out"),
        "bug2": ("    bal, out = 0, []\n    for d, a in rows:\n        bal = round(bal + parse_amount(a), 2)\n"
                 "        out.append((d, bal))\n    return out"),
    },
}

README = """ledger.py: intended behavior

parse_amount(s)          text to float. Handles '$', thousands commas, and accounting negatives: '(45.00)' is -45.0
month_key(d)             'YYYY-MM-DD' to 'YYYY-MM'
monthly_totals(rows)     rows are (date, amount_text); returns {month: total}, each total rounded to 2 decimals
top_n(totals, n)         the n months with the largest ABSOLUTE total, biggest first, ties broken by month name
running_balance(rows, start)  list of (date, balance after that row), beginning from start, balances rounded to 2 decimals

test_visible.py has a few checks. Passing them does not prove everything works.
"""

VISIBLE = '''import ledger as t

def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)

check("parse $12", t.parse_amount("$12") == 12.0)
check("month_key", t.month_key("2026-03-05") == "2026-03")
check("monthly_totals basic", t.monthly_totals([("2026-01-02", "5"), ("2026-01-09", "6")]) == {"2026-01": 11.0})
check("top_n one", t.top_n({"a": 1, "b": 2}, 1) == [("b", 2)])
'''

CASES = [
    {"fn": "parse_amount", "args": ["1,234.50"], "expect": 1234.5},
    {"fn": "parse_amount", "args": ["(45.00)"], "expect": -45.0},
    {"fn": "parse_amount", "args": ["$12"], "expect": 12.0},
    {"fn": "parse_amount", "args": ["7"], "expect": 7.0},
    {"fn": "month_key", "args": ["2026-03-05"], "expect": "2026-03"},
    {"fn": "month_key", "args": ["2025-12-31"], "expect": "2025-12"},
    {"fn": "monthly_totals", "args": [[["2026-01-05", "0.10"], ["2026-01-06", "0.20"]]], "expect": {"2026-01": 0.3}},
    {"fn": "monthly_totals", "args": [[["2026-01-02", "$1,000.00"], ["2026-02-03", "(250.00)"]]],
     "expect": {"2026-01": 1000.0, "2026-02": -250.0}},
    {"fn": "top_n", "args": [{"a": 5, "b": -9, "c": 9}, 2], "expect": [["b", -9], ["c", 9]]},
    {"fn": "top_n", "args": [{"a": 1, "b": 2, "c": 3}, 2], "expect": [["c", 3], ["b", 2]]},
    {"fn": "running_balance", "args": [[["d1", "10"], ["d2", "(4)"]], 100], "expect": [["d1", 110.0], ["d2", 106.0]]},
    {"fn": "running_balance", "args": [[], 5], "expect": []},
]


def _source(variants):
    out = ['"""Ledger helpers."""\n']
    for fn, spec in IMPLS.items():
        out.append(f"\ndef {fn}({spec['sig']}):\n{spec[variants[fn]]}\n")
    return "".join(out)


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    buggy = rng.sample(list(IMPLS), 4)
    variants = {fn: (rng.choice(["bug1", "bug2"]) if fn in buggy else "ok") for fn in IMPLS}
    put(workspace / "ledger.py", _source(variants))
    put(workspace / "README.txt", README)
    put(workspace / "test_visible.py", VISIBLE)
    save_answer(workspace, {"variants": variants})
    return ("ledger.py has bugs in several of its functions, and some functions depend on others. README.txt describes the "
            "intended behavior of each function and test_visible.py runs a few checks (python test_visible.py). Fix the bugs "
            "by editing ledger.py. The visible checks are only a sample: the file will be graded on more cases than they cover.")


def check(workspace: Path, runner=None) -> float:
    passed, total = run_cases(workspace, "ledger", CASES, runner=runner)
    return round(passed / total, 4)


def solve(workspace: Path, frac: float = 1.0):
    ws = Path(workspace)
    variants = load_answer(ws)["variants"]
    buggy = [fn for fn, v in variants.items() if v != "ok"]
    for fn in buggy[: int(round(len(buggy) * frac))]:
        variants[fn] = "ok"
    put(ws / "ledger.py", _source(variants))
