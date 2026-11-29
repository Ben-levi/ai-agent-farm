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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import harness as harness_mod
import puzzles
from farm import live_state
from farm.common import Budget, load_env, parse_seeds
from farm.runner import Job, run_jobs

AVG_TOKENS_PER_RUN = 15_000  # observed on the original puzzles; the harder ones will use more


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
    a = ap.parse_args()

    load_env()
    pz = puzzles.ALL if a.puzzles == "all" else a.puzzles.split(",")
    for h in a.harnesses.split(","):
        harness_mod.load(h)
    jobs = [Job(p, s, m, h, f, epoch=e) for p, s, m, h, f, e in itertools.product(
        pz, parse_seeds(a.seeds), a.models.split(","), a.harnesses.split(","), a.framings.split(","), range(1, a.epochs + 1))]
    print(f"{len(jobs)} runs, {a.workers} at a time, cap ${a.max_usd}, rough size {len(jobs) * AVG_TOKENS_PER_RUN:,} tokens")
    if a.dry_run:
        for j in jobs[:20]:
            print(" ", j.puzzle, j.seed, j.model, j.harness, j.framing)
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


if __name__ == "__main__":
    main()
