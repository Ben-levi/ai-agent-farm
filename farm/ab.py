"""Harness A/B test: run two harnesses on the same puzzles and seeds, then give a paired verdict.

Usage (from the project root):
  python -m farm.ab --a bare --b careful --puzzles fix_bug_hard,inventory_audit --seeds 1-5 --epochs 2 --max-usd 0.5
  python -m farm.ab --a bare --b guided --puzzles hard --seeds dev --dry-run

Runs of A and B are interleaved so both see the same conditions. The verdict pairs them by (puzzle, seed),
averages repeats, and reports the mean score difference (B minus A) with a 95% bootstrap interval. Repeats of the
same job also measure the noise floor. Each test is saved as results/ab-<time>.json for the report and dashboard.
Puzzles: names, "easy", "hard" or "all". Seeds: list, range, "dev" (1-20) or "test" (101-120, held out).
"""
import argparse
import itertools
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import harness as harness_mod
import puzzles
from agent.sandbox import Sandbox
from analyze.stats import bootstrap_ci, noise_floor, paired_diff
from farm import live_state
from farm import runner as runner_mod
from farm.common import Budget, config_hash, load_env, parse_seeds
from farm.runner import Job, run_jobs


def summarize(results, a, b):
    """The paired verdict from run results. Pure function: also used by tests."""
    ok = [r for r in results if r.get("score") is not None and not r.get("error") and not r.get("skipped")]
    by = {a: defaultdict(list), b: defaultdict(list)}
    for r in ok:
        j = r["job"]
        by[j["harness"]][(j["puzzle"], j["seed"])].append(r["score"])
    mean = lambda xs: sum(xs) / len(xs) if xs else None
    sa = {k: mean(v) for k, v in by[a].items()}
    sb = {k: mean(v) for k, v in by[b].items()}
    d = paired_diff(sa, sb)
    if d is None:
        verdict = "no pairs: nothing finished under both harnesses for the same puzzle and seed"
    elif d["ci"] and d["ci"][0] > 0:
        verdict = f"{b} scored higher than {a}, by more than chance"
    elif d["ci"] and d["ci"][1] < 0:
        verdict = f"{a} scored higher than {b}, by more than chance"
    else:
        verdict = "no clear difference: the data cannot tell them apart"
    per_puzzle = {}
    for p in sorted({k[0] for k in set(sa) & set(sb)}):
        keys = [k for k in sa if k[0] == p and k in sb]
        per_puzzle[p] = {"pairs": len(keys), "a": mean([sa[k] for k in keys]), "b": mean([sb[k] for k in keys]),
                         "diff": mean([sb[k] - sa[k] for k in keys])}

    def side(h):
        rs = [r for r in ok if r["job"]["harness"] == h]
        costs = [r["cost"] for r in rs if r.get("cost") is not None]
        return {"runs": len(rs), "mean": mean([r["score"] for r in rs]), "ci": bootstrap_ci([r["score"] for r in rs]),
                "pass_rate": mean([1.0 if r["score"] >= 1 else 0.0 for r in rs]),
                "tokens": mean([r["tokens_in"] + r["tokens_out"] for r in rs]),
                "cost": mean(costs) if costs else None, "turns": mean([r["turns"] for r in rs])}

    nf = noise_floor(((r["job"]["puzzle"], r["job"]["seed"], r["job"]["harness"]), r["score"]) for r in ok)
    return {"verdict": verdict, "paired": d, "per_puzzle": per_puzzle, "a_side": side(a), "b_side": side(b),
            "noise": {"sd": nf[0], "repeated_jobs": nf[1]} if nf else None,
            "failed": sum(1 for r in results if r.get("error")), "skipped": sum(1 for r in results if r.get("skipped"))}


def run_ab(a, b, puzzle_names, seeds, epochs=2, model="claude-haiku-5-5", framing="none", workers=4,
           budget=None, per_run_tokens=100_000, quiet=False, sandbox_factory=Sandbox):
    started = time.time()
    jobs = [Job(p, s, model, h, framing, epoch=e)
            for p, s, e, h in itertools.product(puzzle_names, seeds, range(1, epochs + 1), (a, b))]
    hashes = {h: config_hash(model, harness_mod.load(h), harness_mod.system_prompt(harness_mod.load(h), framing))
              for h in (a, b)}
    results = run_jobs(jobs, workers, budget, per_run_tokens=per_run_tokens, quiet=quiet, sandbox_factory=sandbox_factory)
    out = {"kind": "ab", "id": f"ab-{int(started)}", "a": a, "b": b, "config_hash": hashes, "model": model,
           "framing": framing, "puzzles": puzzle_names, "seeds": seeds, "epochs": epochs,
           "started": started, "finished": time.time(),
           "spent_usd": round(budget.usd, 6) if budget else None, "budget_tripped": budget.tripped if budget else None,
           **summarize(results, a, b),
           "runs": [{"run_id": r.get("run_id"), **{k: r["job"][k] for k in ("puzzle", "seed", "harness", "epoch")},
                     "score": r.get("score"), "tokens": (r.get("tokens_in") or 0) + (r.get("tokens_out") or 0),
                     "cost": r.get("cost"), "error": r.get("error"), "skipped": r.get("skipped", False)}
                    for r in results]}
    runner_mod.RESULTS.mkdir(parents=True, exist_ok=True)
    (runner_mod.RESULTS / f"{out['id']}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                                         encoding="utf-8", newline="\n")
    return out


def describe(out):
    f = lambda x, spec=".2f": "-" if x is None else format(x, spec)
    lines = [f"A = {out['a']}   B = {out['b']}   model {out['model']}   framing {out['framing']}",
             f"verdict: {out['verdict']}"]
    d = out["paired"]
    if d:
        ci = f"[{d['ci'][0]:+.3f}, {d['ci'][1]:+.3f}]" if d["ci"] else "-"
        lines.append(f"pairs {d['n']}   mean difference (B minus A) {d['mean_diff']:+.3f}   95% CI {ci}   "
                     f"B better {d['wins']}, worse {d['losses']}, tied {d['ties']}")
    for name, s in (("A", out["a_side"]), ("B", out["b_side"])):
        lines.append(f"  {name}: mean {f(s['mean'])}  pass {f(s['pass_rate'], '.0%')}  turns {f(s['turns'], '.1f')}  "
                     f"tokens {f(s['tokens'], ',.0f')}  cost {f(s['cost'], '.4f')}  ({s['runs']} runs)")
    for p, v in out["per_puzzle"].items():
        lines.append(f"  {p:<18} A {f(v['a'])}  B {f(v['b'])}  diff {f(v['diff'], '+.2f')}  ({v['pairs']} pairs)")
    nz = out["noise"]
    lines.append(f"rerun noise: SD {nz['sd']:.3f} over {nz['repeated_jobs']} repeated jobs" if nz else
                 "rerun noise: unknown (use --epochs 2 or more)")
    if d and d["n"] < 10:
        lines.append(f"only {d['n']} pairs: aim for 10 or more before trusting a verdict")
    if out["failed"] or out["skipped"]:
        lines.append(f"{out['failed']} runs failed and {out['skipped']} were skipped; they are not in the verdict")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a", required=True, help="baseline harness")
    ap.add_argument("--b", required=True, help="variant harness")
    ap.add_argument("--puzzles", default="hard")
    ap.add_argument("--seeds", default="1-5")
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--framing", default="none", choices=list(harness_mod.FRAMINGS))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-usd", type=float, default=0.5)
    ap.add_argument("--per-run-tokens", type=int, default=100_000)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.a == a.b:
        raise SystemExit("A and B must be different harnesses")
    for h in (a.a, a.b):
        try:
            harness_mod.load(h)
        except harness_mod.HarnessError as e:
            raise SystemExit(str(e))
    try:
        pz, seeds = puzzles.select(a.puzzles), parse_seeds(a.seeds)
    except ValueError as e:
        raise SystemExit(str(e))
    n = len(pz) * len(seeds) * a.epochs * 2
    print(f"{n} runs: {len(pz)} puzzles x {len(seeds)} seeds x {a.epochs} repeats x 2 harnesses, cap ${a.max_usd}")
    if a.dry_run:
        print("(dry run, nothing started)")
        return 0
    load_env()
    live = live_state.get("ab")
    out = run_ab(a.a, a.b, pz, seeds, a.epochs, a.model, a.framing, a.workers, Budget(max_usd=a.max_usd),
                 a.per_run_tokens)
    live.close()
    print("\n" + describe(out))
    print(f"\nsaved results/{out['id']}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
