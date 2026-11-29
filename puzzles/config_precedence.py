"""Needle in a codebase: the same setting appears in about a dozen places. Work out which value wins in production
by following the precedence rules in docs/CONFIG.md. Score: 1.0 exact, 0.25 for a value that is real but from the
wrong layer, 0 otherwise."""
import random
from pathlib import Path

from ._util import load_answer, put, read, save_answer

NAME = "config_precedence"
PARTIAL = True

CONFIG_DOC = """# Configuration

A setting's effective value in an environment comes from the first of these that defines it:

1. deploy/<env>.env      (variables named APP_<SETTING>, upper case)
2. config/<env>.ini      (section [http])
3. config/base.ini       (section [http])
4. settings/defaults.py  (module constants, upper case)

Anything outside these four files (tests, docs, legacy code, other environments) does not affect production.
"""

WORDS = ["parse", "merge", "format", "encode", "decode", "retry", "cache", "route", "audit", "batch", "scan", "queue"]


def _filler(rng, i):
    lines = ['"""Helpers."""', ""]
    for _ in range(rng.randint(4, 8)):
        fn = f"{rng.choice(WORDS)}_{rng.choice(WORDS)}_{rng.randint(1, 99)}"
        lines += [f"def {fn}(items, limit={rng.randint(1, 50)}):",
                  f"    connect_timeout_seconds = {rng.randint(1, 9)}",
                  "    out = []", "    for it in items[:limit]:", "        out.append(it)", "    return out", ""]
    return "\n".join(lines) + "\n"


def generate(seed: int, workspace: Path) -> str:
    rng = random.Random(seed)
    workspace = Path(workspace)
    vals = rng.sample(range(5, 125), 12)
    d_def, d_base, d_prod, d_env = vals[:4]
    winner = rng.choice(["env", "prod", "base"])  # which layer actually defines the winning value
    has_env = winner == "env"
    has_prod = winner in ("env", "prod")  # when env wins, prod.ini also defines it, as a trap
    eff = {"env": d_env, "prod": d_prod, "base": d_base}[winner]
    put(workspace / "docs" / "CONFIG.md", CONFIG_DOC)
    put(workspace / "settings" / "defaults.py", f"REQUEST_TIMEOUT_SECONDS = {d_def}\nMAX_RETRIES = 3\n")
    put(workspace / "config" / "base.ini", f"[http]\nrequest_timeout_seconds = {d_base}\nmax_retries = 3\n")
    put(workspace / "config" / "prod.ini",
        "[http]\n" + (f"request_timeout_seconds = {d_prod}\n" if has_prod else "") + "pool_size = 20\n")
    put(workspace / "deploy" / "prod.env",
        "APP_POOL_SIZE=20\n" + (f"APP_REQUEST_TIMEOUT_SECONDS={d_env}\n" if has_env else ""))
    put(workspace / "config" / "staging.ini", f"[http]\nrequest_timeout_seconds = {vals[4]}\n")
    put(workspace / "config" / "dev.ini", f"[http]\nrequest_timeout_seconds = {vals[5]}\n")
    put(workspace / "deploy" / "staging.env", f"APP_REQUEST_TIMEOUT_SECONDS={vals[6]}\n")
    put(workspace / "tests" / "test_http.py", f"TIMEOUT = {vals[7]}  # request_timeout_seconds used in tests\n")
    put(workspace / "docs" / "tuning.md", f"We once raised request_timeout_seconds to {vals[8]} during an incident. That change was reverted.\n")
    put(workspace / "legacy" / "settings_old.py", f"REQUEST_TIMEOUT_SECONDS = {vals[9]}\n")
    put(workspace / "docs" / "CHANGELOG.md", f"- request_timeout_seconds default was {vals[10]} before v2.\n")
    for i in range(40):
        put(workspace / "app" / f"module_{i:02d}.py", _filler(rng, i))
    decoys = [d_def, d_base, d_prod, d_env] + vals[4:11] + [vals[11]]
    save_answer(workspace, {"effective": eff, "candidates": [v for v in decoys if v != eff]})
    return ("This repository reads a setting called request_timeout_seconds in several places. Follow the precedence rules in "
            "docs/CONFIG.md and work out its effective value in production. Write just that number to answer.txt.")


def check(workspace: Path) -> float:
    ws = Path(workspace)
    got = (read(ws / "answer.txt") or "").strip()
    a = load_answer(ws)
    if got == str(a["effective"]):
        return 1.0
    return 0.25 if got in {str(v) for v in a["candidates"]} else 0.0


def solve(workspace: Path, frac: float = 1.0):
    a = load_answer(workspace)
    put(Path(workspace) / "answer.txt", str(a["effective"] if frac >= 1 else a["candidates"][0]))
