"""A season: many races over several puzzles and seeds, with points and three separate tables.

One race says little, because the same agent wins or loses by luck. A season averages that out.
Lane order rotates each race so no contestant always starts in the same slot.

Usage:
  python -m farm.season --puzzles sort_files,crm_dedupe --seeds 1-5 \
      --contestants "bare=claude-haiku-5-5@bare,careful=claude-haiku-5-5@careful" --max-usd 1
"""
import argparse
import itertools
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import puzzles
from farm.common import ROOT, Budget, KillSwitch, load_env, parse_seeds
from farm.race import parse_contestants, race


def avg(xs):
    return sum(xs) / len(xs) if xs else None


def show(title, head, rows):
    print(f"\n{title}")
    w = [max(len(str(x)) for x in col) for col in zip(head, *rows)]
    print("  " + "  ".join(h.ljust(n) for h, n in zip(head, w)))
    for r in rows:
        print("  " + "  ".join(str(x).ljust(n) for x, n in zip(r, w)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--puzzles", default="sort_files")
    ap.add_argument("--seeds", default="1-3")
    ap.add_argument("--contestants", required=True)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--framing", default="race")
    ap.add_argument("--max-usd", type=float, default=1.0)
    a = ap.parse_args()
    load_env()
    cs = parse_contestants(a.contestants)
    names = a.puzzles.split(",") if a.puzzles != "all" else puzzles.ALL
    grid = list(itertools.product(names, parse_seeds(a.seeds)))
    budget, kill = Budget(max_usd=a.max_usd), KillSwitch()
    T = {c["name"]: {"points": 0, "wins": 0, "finishes": 0, "times": [], "tokens": [], "costs": []} for c in cs}
    done = 0
    try:
        for i, (p, s) in enumerate(grid):
            if kill.event.is_set():
                break
            k = i % len(cs)
            order = cs[k:] + cs[:k]
            out = race(p, s, order, a.timeout, 1.0, a.framing, budget, kill, live=False)
            done += 1
            for r in out["contestants"]:
                t = T[r["name"]]
                t["points"] += r["points"]
                if r["finish"] is not None:
                    t["finishes"] += 1
                    t["times"].append(r["finish"])
                    t["tokens"].append(r["tokens_in"] + r["tokens_out"])
                    if r["cost"] is not None:
                        t["costs"].append(r["cost"])
                    t["wins"] += r["rank"] == 1
            winner = out["contestants"][0]
            print(f"  race {i + 1}/{len(grid)}  {p} s{s}: {winner['name']} {'wins in ' + str(winner['finish']) + 's' if winner['finish'] is not None else '(nobody finished)'}")
    except KeyboardInterrupt:
        kill.event.set()
        print("\n[Ctrl-C] season stopped")
    finally:
        kill.close()
    if not done:
        return
    order = sorted(T, key=lambda n: -T[n]["points"])
    show(f"Championship ({done} races)", ["contestant", "points", "wins", "finished"],
         [[n, T[n]["points"], T[n]["wins"], f"{T[n]['finishes']}/{done}"] for n in order])
    fmt = lambda x, spec: "-" if x is None else format(x, spec)
    show("Speed: mean finish time when it finished", ["contestant", "seconds"],
         [[n, fmt(avg(T[n]["times"]), ".1f")] for n in sorted(T, key=lambda n: avg(T[n]["times"]) or 1e9)])
    show("Thrift: tokens and dollars per passing run", ["contestant", "tokens", "dollars"],
         [[n, fmt(avg(T[n]["tokens"]), ",.0f"), fmt(avg(T[n]["costs"]), ".4f")] for n in sorted(T, key=lambda n: avg(T[n]["tokens"]) or 1e9)])
    show("Reliability: share of races passed", ["contestant", "pass rate"],
         [[n, f"{100 * T[n]['finishes'] / done:.0f}%"] for n in sorted(T, key=lambda n: -T[n]["finishes"])])
    print(f"\n{budget.line()}")
    path = ROOT / "results" / f"season-{int(time.time())}.json"
    path.write_text(json.dumps({"races": done, "table": T}, indent=1), encoding="utf-8", newline="\n")
    print(f"saved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
