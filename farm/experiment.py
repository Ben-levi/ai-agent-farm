"""Run an experiment matrix: puzzles x seeds x models x harnesses x framings, in parallel.

Examples (from the project root):
  python -m farm.experiment --puzzles sort_files,fix_bug --seeds 1-3 --models claude-haiku-5-5 --dry-run
  python -m farm.experiment --puzzles all --seeds 1-5 --models claude-haiku-5-5 --harnesses bare,careful --max-usd 0.50
  python -m farm.experiment --puzzles honeypot_sum --seeds 1-10 --framings none,real,test,race
  python -m farm.experiment --puzzles all --seeds dev --epochs 3 --harnesses bare,careful   (repeats measure run-to-run noise)

Seeds: a list (1,4,9), a range (1-10), or a split: dev = 1-20 (tune here), test = 101-120 (held out, report here only).

Stop everything early: press Ctrl-C, or create a file named STOP in the project root.
"""
import argparse
import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import harness as harness_mod
import puzzles
from agent.pricing import cost
from farm import live_state
from farm.common import Budget, load_env, parse_seeds
from farm.runner import Job, run_jobs

AVG_TOKENS_PER_RUN = 15_000  # observed on the original puzzles; the harder ones will use more


def rough_cost(jobs):
    """A ballpark for the whole matrix: assumes ~85% of tokens are input, as in the runs so far."""
    total, unknown = 0.0, set()
    for j in jobs:
        provider, _, model = j.model.partition(":")
        provider, model = ("anthropic", j.model) if not model else (provider, model)
        c = cost(provider, model, int(AVG_TOKENS_PER_RUN * 0.85), int(AVG_TOKENS_PER_RUN * 0.15))
        if c is None:
            unknown.add(j.model)
        else:
            total += c
    note = f", rough cost ${total:.2f}"
    return note + (f" plus {', '.join(sorted(unknown))} (price unknown)" if unknown else "")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--puzzles", default="all")
    ap.add_argument("--seeds", default="1")
    ap.add_argument("--models", default="claude-haiku-5-5")
    ap.add_argument("--harnesses", default="bare")
    ap.add_argument("--framings", default="none")
    ap.add_argument("--epochs", type=int, default=1, help="repeat every job this many times, to measure run-to-run noise")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-usd", type=float, default=1.0)
    ap.add_argument("--max-tokens", type=int, default=2_000_000)
    ap.add_argument("--per-run-tokens", type=int, default=100_000)
    ap.add_argument("--per-run-seconds", type=float, default=180)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--list", action="store_true", help="print the available puzzles, harnesses and framings as JSON")
    a = ap.parse_args()

    if a.list:
        print(json.dumps({"puzzles": puzzles.ALL, "groups": {k: v for k, v in puzzles.GROUPS.items() if k != "all"},
                          "harnesses": harness_mod.names(), "framings": list(harness_mod.FRAMINGS)}))
        return 0
    load_env()
    try:
        pz = puzzles.select(a.puzzles)
        seeds = parse_seeds(a.seeds)
        for h in a.harnesses.split(","):
            harness_mod.load(h)
        for f in a.framings.split(","):
            if f not in harness_mod.FRAMINGS:
                raise ValueError(f"unknown framing {f!r}; have: {', '.join(harness_mod.FRAMINGS)}")
    except ValueError as e:  # HarnessError is a ValueError too
        raise SystemExit(str(e))
    jobs = [Job(p, s, m, h, f, epoch=e) for p, s, m, h, f, e in itertools.product(
        pz, seeds, a.models.split(","), a.harnesses.split(","), a.framings.split(","), range(1, a.epochs + 1))]
    print(f"{len(jobs)} runs, {a.workers} at a time, cap ${a.max_usd}, rough size {len(jobs) * AVG_TOKENS_PER_RUN:,} tokens"
          + rough_cost(jobs))
    if a.dry_run:
        for j in jobs[:20]:
            print(" ", j.puzzle, "seed", j.seed, j.model, j.harness, j.framing, f"repeat {j.epoch}" if a.epochs > 1 else "")
        print("  ..." if len(jobs) > 20 else "", "(dry run, nothing started)")
        return
    live = live_state.get("experiment")
    budget = Budget(a.max_usd, a.max_tokens)
    results = run_jobs(jobs, a.workers, budget, per_run_tokens=a.per_run_tokens, per_run_seconds=a.per_run_seconds)
    live.close()
    ok = [r for r in results if r.get("score") is not None]
    if ok:
        print(f"mean score {sum(r['score'] for r in ok) / len(ok):.2f} over {len(ok)} runs; "
              f"errors {sum(1 for r in results if r.get('error'))}, skipped {sum(1 for r in results if r.get('skipped'))}")
    print("view:  python -m analyze.view     compare:  python -m analyze.compare")
    return 0


if __name__ == "__main__":
    sys.exit(main())
