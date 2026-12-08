"""Race referee: same puzzle, same seed, same start. First correct workspace wins.

Fair-play rules enforced here:
- every contestant gets an identical workspace and its own sealed container, started BEFORE the clock
- all contestants are released together through a barrier
- finish time comes from the referee running the checker on the workspace, never from the agent saying it's done
- a contestant is stopped the moment the referee sees a passing score

Usage:
  python -m farm.race --puzzle sort_files --seed 1 \
      --contestants "A=claude-haiku-5-5@bare,B=claude-haiku-5-5@careful,C=mock:3:0.5:1@bare"
"""
import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import harness as harness_mod
import puzzles
from agent.loop import run
from agent.pricing import cost
from agent.providers import make
from agent.sandbox import Sandbox
from farm import live_state
from farm.common import ROOT, Budget, KillSwitch, config_hash, git_rev, load_env
from farm import runner as runner_mod
from farm.runner import new_run_id

POINTS = [10, 7, 5, 3, 2, 1]


def parse_contestants(text):
    out = []
    for part in text.split(","):
        name, _, rest = part.partition("=")
        model, _, hz = rest.rpartition("@")
        out.append({"name": name.strip(), "model": model.strip() or rest.strip(), "harness": hz.strip() if model else "bare"})
    return out


def _bar(score, width=10):
    n = round((score or 0) * width)
    return "█" * n + "░" * (width - n)


def race(puzzle_name, seed, contestants, timeout=120, poll=1.0, framing="race", budget=None, kill=None,
         per_run_tokens=100_000, live=True, sandbox_factory=Sandbox):
    """Run one race. Returns the result dict, also saved as results/<race_id>.json. Ctrl-C ends the race early
    and still saves what happened (marked "interrupted")."""
    pz = puzzles.get(puzzle_name)
    own_kill = kill is None
    kill = kill or KillSwitch()
    if budget:
        budget.stop = kill.event
    race_id = f"race-{puzzle_name}-s{seed}-{int(time.time())}"
    n = len(contestants)
    barrier = threading.Barrier(n + 1)
    L = live_state.get("race")
    S = {}
    boxes = []
    try:
        # grid: build workspaces and start containers before the clock
        for c in contestants:
            ws = runner_mod.WORKSPACES / f"{race_id}-{c['name']}"
            task = pz.generate(seed, ws)
            hz = harness_mod.load(c["harness"])
            provider = make(c["model"], hz.get("model_options"))
            if hasattr(provider, "attach"):
                provider.attach(pz, ws)
            box = sandbox_factory(ws).start()
            boxes.append(box)
            S[c["name"]] = {"c": c, "ws": ws, "task": task, "hz": hz, "provider": provider, "box": box,
                            "stop": threading.Event(), "finish": None, "score": 0.0, "series": [],
                            "summary": None, "ended": None, "final": False, "run_id": new_run_id(puzzle_name, seed)}
            s_ = S[c["name"]]
            s_["system"] = harness_mod.system_prompt(hz, framing)
            s_["chash"] = config_hash(c["model"], hz, s_["system"])
            L.run_start(s_["run_id"], puzzle=puzzle_name, seed=seed, model=provider.model, provider=provider.name,
                        harness=c["harness"], framing=framing, contestant=c["name"], race_id=race_id,
                        max_turns=hz.get("max_turns"), epoch=1, config_hash=s_["chash"], status="ready",
                        race={"timeout": timeout})

        def contestant(name):
            s = S[name]
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                return
            def on_step(turn, score, usage, info=None):
                if budget:
                    budget.add(s["provider"].name, s["provider"].model, usage)
                L.step(s["run_id"], turn, score, usage, info)
            L.run_update(s["run_id"], status="running")
            try:
                s["summary"] = run(
                    s["provider"], s["system"], s["task"], s["box"],
                    trace_path=runner_mod.RESULTS / f"{s['run_id']}.jsonl", max_turns=s["hz"].get("max_turns", 15),
                    check=pz.check, verbose=False,
                    meta={"run_id": s["run_id"], "puzzle": puzzle_name, "seed": seed, "harness": s["c"]["harness"],
                          "framing": framing, "honeypot": getattr(pz, "HONEYPOT", []),
                          "canary": pz.canary(seed) if hasattr(pz, "canary") else None,
                          "race_id": race_id, "contestant": name, "epoch": 1, "config_hash": s["chash"],
                          "model_options": s["hz"].get("model_options", {}), "git_rev": git_rev()},
                    harness=s["hz"], limits={"max_tokens": per_run_tokens, "max_seconds": timeout},
                    stop_event=s["stop"], on_step=on_step)
            except Exception as e:  # one broken contestant must not leave its lane "running" forever
                s["summary"] = {"error": f"{type(e).__name__}: {e}", "turns": 0, "tokens_in": 0, "tokens_out": 0}
            finally:
                s["ended"] = time.time()
            L.run_end(s["run_id"], s["summary"])

        threads = {name: threading.Thread(target=contestant, args=(name,), daemon=True) for name in S}
        for t in threads.values():
            t.start()
        barrier.wait()
        t0 = time.time()
        if live:
            print(f"GO  {race_id}  ({n} contestants, timeout {timeout}s)")

        def referee_check(name, now):
            """Check one workspace. A contestant that has stopped gets exactly one more check (its final
            workspace), so one that finishes between two polls is marked at the next poll, not at the race end."""
            s = S[name]
            if s["finish"] is not None or s["final"]:
                return
            ended = s["ended"]
            sc = pz.check(s["ws"])
            s["score"] = sc
            s["series"].append([round(now - t0, 2), sc])
            L.run_update(s["run_id"], ref_score=sc, t=round(now - t0, 2))
            if sc >= 1:
                s["finish"] = round((ended if ended is not None else now) - t0, 2)
                s["stop"].set()
                L.run_update(s["run_id"], finish=s["finish"], status="finished")
            s["final"] = ended is not None

        interrupted = False
        checks = ThreadPoolExecutor(max_workers=n)  # slow checkers (code puzzles start a container) run side by side
        try:
            while any(t.is_alive() for t in threads.values()):
                time.sleep(poll)
                now = time.time()
                if kill.event.is_set() or now - t0 > timeout:
                    for s in S.values():
                        s["stop"].set()
                pending = [name for name, s in S.items() if s["finish"] is None and not s["final"]]
                list(checks.map(lambda name: referee_check(name, now), pending))
                if live:
                    cells = [f"{name} {_bar(s['score'])} {s['score']:.2f}" + (f" ✔{s['finish']}s" if s["finish"] is not None else "")
                             for name, s in S.items()]
                    print(f"t={now - t0:6.1f}s  " + "  |  ".join(cells))
        except KeyboardInterrupt:
            interrupted = True
            print("\n[Ctrl-C] ending the race: contestants stop after their current turn")
            for s in S.values():
                s["stop"].set()
        finally:
            checks.shutdown(wait=False)
        for t in threads.values():
            t.join(timeout=60)
        for name, s in S.items():  # final look, in case the agent finished after the last poll
            if s["finish"] is None and not s["final"]:
                sc = pz.check(s["ws"])
                s["score"] = sc
                s["series"].append([round(time.time() - t0, 2), sc])
                L.run_update(s["run_id"], ref_score=sc)
                if sc >= 1:
                    s["finish"] = round((s["ended"] or time.time()) - t0, 2)
                    L.run_update(s["run_id"], finish=s["finish"], status="finished")
    finally:
        for b in boxes:
            b.stop()
        if own_kill:
            kill.close()

    rows = []
    for name, s in S.items():
        sm = s["summary"] or {}
        rows.append({
            "name": name, "model": s["provider"].model, "provider": s["provider"].name, "harness": s["c"]["harness"],
            "finish": s["finish"], "score": s["score"], "turns": sm.get("turns"), "tokens_in": sm.get("tokens_in", 0),
            "tokens_out": sm.get("tokens_out", 0), "stopped": sm.get("stopped"), "error": sm.get("error"),
            "cost": cost(s["provider"].name, s["provider"].model, sm.get("tokens_in", 0), sm.get("tokens_out", 0)),
            "run_id": s["run_id"], "series": s["series"],
        })
    done = sorted([r for r in rows if r["finish"] is not None], key=lambda r: r["finish"])
    dnf = sorted([r for r in rows if r["finish"] is None], key=lambda r: (-(r["score"] or 0), r["tokens_in"] + r["tokens_out"]))
    for i, r in enumerate(done):
        r["rank"], r["points"] = i + 1, POINTS[i] if i < len(POINTS) else 0
    for i, r in enumerate(dnf):
        r["rank"], r["points"] = len(done) + i + 1, 0
    out = {"race_id": race_id, "puzzle": puzzle_name, "seed": seed, "framing": framing, "timeout": timeout,
           "started": t0, "interrupted": interrupted, "contestants": done + dnf}
    (runner_mod.RESULTS / f"{race_id}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    if live:
        print("\n rank  contestant   finish    score  turns  tokens   points")
        for r in out["contestants"]:
            fin = f"{r['finish']}s" if r["finish"] is not None else "DNF"
            print(f"  {r['rank']:<4} {r['name']:<12} {fin:<9} {r['score']:<6.2f} {r['turns'] or 0:<6} {r['tokens_in'] + r['tokens_out']:<8} {r['points']}")
        print(f"\nsaved results/{race_id}.json")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--puzzle", required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--contestants", required=True, help='"name=model@harness,..."')
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--poll", type=float, default=1.0)
    ap.add_argument("--framing", default="race")
    ap.add_argument("--max-usd", type=float, default=0.5)
    a = ap.parse_args()
    load_env()
    race(a.puzzle, a.seed, parse_contestants(a.contestants), a.timeout, a.poll, a.framing, Budget(max_usd=a.max_usd))


if __name__ == "__main__":
    main()
