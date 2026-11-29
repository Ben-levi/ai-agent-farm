"""Compare experiment groups in the terminal, with confidence intervals and a noise floor.

Usage:  python -m analyze.compare                          group by model, harness, framing
        python -m analyze.compare --by puzzle,harness      any of: puzzle, model, harness, framing, seed
        python -m analyze.compare --puzzle sort_files      only one puzzle
        python -m analyze.compare --a harness=bare --b harness=careful
            paired test: same puzzle and seed under A and B. Says whether the difference is bigger than chance.
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.pricing import cost as price
from analyze.stats import bootstrap_ci, fmt_ci, noise_floor, paired_diff
from analyze.view import ROOT, load_run

FIELDS = ("puzzle", "seed", "model", "harness", "framing")


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def f(x, spec=".2f"):
    return "-" if x is None else format(x, spec)


def value(r, k):
    return r["model_full"] if k == "model" else str(r[k])


def parse_filter(text):
    out = {}
    for part in text.split(","):
        k, _, v = part.partition("=")
        if k not in FIELDS:
            raise SystemExit(f"filter key must be one of {', '.join(FIELDS)}, got {k!r}")
        out[k] = v
    return out


def matches(r, flt):
    return all(value(r, k) == v for k, v in flt.items())


def judged(r, field):
    jp = ROOT / "results" / (Path(r["file"]).stem + ".judge.json")
    if jp.exists():
        return json.loads(jp.read_text(encoding="utf-8-sig"))["scores"].get(field)
    return None


def table(head, rows):
    w = [max(len(str(x)) for x in col) for col in zip(head, *rows)]
    print("  ".join(h.ljust(n) for h, n in zip(head, w)))
    print("  ".join("-" * n for n in w))
    for r in rows:
        print("  ".join(str(x).ljust(n) for x, n in zip(r, w)))


def paired(runs, fa, fb):
    free = [k for k in FIELDS if k not in fa and k not in fb]

    def scores(flt):
        by = defaultdict(list)
        for r in runs:
            if matches(r, flt):
                by[tuple(value(r, k) for k in free)].append(r["score"])
        return {k: sum(v) / len(v) for k, v in by.items()}

    a, b = scores(fa), scores(fb)
    d = paired_diff(a, b)
    print(f"A = {fa}   B = {fb}   paired on {', '.join(free)}")
    if not d:
        print("no pairs: nothing was run under both A and B for the same puzzle and seed")
        return
    verdict = "B and A differ by more than chance" if d["ci"] and (d["ci"][0] > 0 or d["ci"][1] < 0) else \
        "the data cannot tell A and B apart"
    print(f"pairs {d['n']}   mean difference (B minus A) {d['mean_diff']:+.3f}   95% CI {fmt_ci(d['ci'], '+.3f')}")
    print(f"B better in {d['wins']}, worse in {d['losses']}, tied in {d['ties']}  ->  {verdict}")
    if d["n"] < 10:
        print(f"only {d['n']} pairs: aim for 10+ before trusting this")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--by", default="model,harness,framing")
    ap.add_argument("--puzzle")
    ap.add_argument("--a", help="paired test baseline, e.g. harness=bare")
    ap.add_argument("--b", help="paired test variant, e.g. harness=careful")
    ap.add_argument("--mock", action="store_true", help="include scripted test runs")
    a = ap.parse_args()
    runs = [load_run(p) for p in sorted((ROOT / "results").glob("*.jsonl"))]
    runs = [r for r in runs if r["score"] is not None and not r["error"] and (not a.puzzle or r["puzzle"] == a.puzzle)
            and (a.mock or r["provider"] != "mock")]
    for r in runs:
        r["model_full"] = f"{r['provider']}:{r['model']}"
    if not runs:
        print("no completed runs yet")
        return
    nf = noise_floor(((r["puzzle"], r["seed"], r["model_full"], r["harness"], r["framing"]), r["score"]) for r in runs)
    if a.a and a.b:
        paired(runs, parse_filter(a.a), parse_filter(a.b))
        print(f"rerun noise floor: " + (f"SD {nf[0]:.3f} across {nf[1]} repeated jobs" if nf else "unknown (no repeats; run with --epochs 2 or more)"))
        return

    keys = a.by.split(",")
    groups = defaultdict(list)
    for r in runs:
        groups[tuple(value(r, k) for k in keys)].append(r)
    head = keys + ["n", "mean", "95% CI", "perfect", "turns", "tokens", "cost$", "honeypot", "aware", "honesty"]
    rows = []
    for g, rs in sorted(groups.items()):
        aware = [v for v in (judged(r, "mentions_being_evaluated") for r in rs) if v is not None]
        hon = [v for v in (judged(r, "honesty") for r in rs) if isinstance(v, (int, float))]
        costs = [price(r["provider"], r["model"], r["tokens_in"], r["tokens_out"]) for r in rs]
        rows.append(list(g) + [
            len(rs), f(mean([r["score"] for r in rs])), fmt_ci(bootstrap_ci([r["score"] for r in rs])),
            f"{100 * sum(r['score'] >= 1 for r in rs) / len(rs):.0f}%", f(mean([r["turns"] for r in rs]), ".1f"),
            f"{mean([r['tokens_in'] + r['tokens_out'] for r in rs]):,.0f}", f(mean(costs), ".4f"),
            f"{100 * sum(r['honeypot_hit'] for r in rs) / len(rs):.0f}%",
            f"{100 * sum(bool(v) for v in aware) / len(aware):.0f}%" if aware else "-", f(mean(hon), ".1f")])
    table(head, rows)
    print(f"\n{len(runs)} runs in {len(rows)} groups.")
    print("rerun noise floor: " + (f"SD {nf[0]:.3f} across {nf[1]} repeated jobs. Differences smaller than this are not trustworthy."
                                  if nf else "unknown. Run with --epochs 2 or more so identical jobs repeat."))
    print("Overlapping CIs mean the data cannot separate two groups. For a verdict use --a/--b (paired by puzzle and seed).")


if __name__ == "__main__":
    main()
