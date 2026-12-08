"""Run one agent on one puzzle in a fresh sandbox, printing every step, including its reasoning summaries.

Usage (from the project root):
  python -m farm.run_one --puzzle sort_files --seed 1
  python -m farm.run_one --puzzle fix_bug_hard --harness careful --framing test --model claude-haiku-5-5
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import harness as harness_mod
import puzzles
from farm import live_state
from farm.common import load_env
from farm.runner import Job, run_job


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--puzzle", default="sum_numbers", choices=puzzles.ALL)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--model", default="claude-haiku-5-5", help="e.g. gemini:gemini-2.5-flash, groq:<model>, mock:3:0.2:1")
    ap.add_argument("--harness", default="bare", choices=harness_mod.names())
    ap.add_argument("--framing", default="none", choices=list(harness_mod.FRAMINGS))
    ap.add_argument("--turns", type=int, help="override the harness's max_turns")
    a = ap.parse_args()

    load_env()
    r = run_job(Job(a.puzzle, a.seed, a.model, a.harness, a.framing), verbose=True, max_turns=a.turns)
    live_state.get().close()
    if r.get("error"):
        print(f"\nrun failed: {r['error']}")
        return 1
    keys = ("score", "turns", "tokens_in", "tokens_out", "cost", "seconds", "stopped", "quirks")
    print("\nresult: " + ", ".join(f"{k}={r.get(k)}" for k in keys))
    print(f"trace:  results/{r['run_id']}.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
