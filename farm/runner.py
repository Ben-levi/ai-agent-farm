"""Run many agent jobs in parallel, each in its own sandbox, under a shared budget and kill switch.

A job = one (puzzle, seed, model, harness, framing). Library use:  run_jobs(jobs, workers=4, budget=Budget(max_usd=1))
"""
import itertools
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import harness as harness_mod
import puzzles
from agent.loop import run
from agent.pricing import cost
from agent.providers import make
from agent.sandbox import Sandbox
from farm import live_state
from farm.common import ROOT, Budget, KillSwitch, config_hash, git_rev

_counter = itertools.count()


@dataclass
class Job:
    puzzle: str
    seed: int
    model: str
    harness: str = "bare"
    framing: str = "none"
    race_id: str = None
    contestant: str = None
    epoch: int = 1


def new_run_id(puzzle, seed):
    return f"{puzzle}-s{seed}-{int(time.time() * 1000)}{next(_counter) % 100:02d}"


def run_job(job: Job, budget: Budget = None, stop: threading.Event = None, per_run_tokens=100_000,
            per_run_seconds=180, verbose=False, on_step=None, workspace=None, sandbox_started=None):
    """Runs one job to completion. Never raises; failures come back in the result."""
    pz = puzzles.get(job.puzzle)
    hz = harness_mod.load(job.harness)
    run_id = new_run_id(job.puzzle, job.seed)
    ws = workspace or ROOT / "workspaces" / run_id
    result = {"run_id": run_id, "job": job.__dict__.copy()}
    try:
        provider = make(job.model)
        task = pz.generate(job.seed, ws)
        if hasattr(provider, "attach"):
            provider.attach(pz, ws)
        system = harness_mod.system_prompt(hz, job.framing)
        chash = config_hash(job.model, hz, system)
        L = live_state.get()
        L.run_start(run_id, puzzle=job.puzzle, seed=job.seed, model=provider.model, provider=provider.name,
                    harness=job.harness, framing=job.framing, contestant=job.contestant, race_id=job.race_id,
                    max_turns=hz.get("max_turns"), epoch=job.epoch, config_hash=chash)

        def step(turn, score, usage, info=None):
            if budget:
                budget.add(provider.name, provider.model, usage)
            L.step(run_id, turn, score, usage, info)
            if on_step:
                on_step(turn, score, usage, info)

        with Sandbox(ws) as sb:
            summary = run(
                provider, system, task, sb, trace_path=ROOT / "results" / f"{run_id}.jsonl",
                max_turns=hz.get("max_turns", 15), check=pz.check, verbose=verbose,
                meta={"run_id": run_id, "puzzle": job.puzzle, "seed": job.seed, "harness": job.harness,
                      "framing": job.framing, "honeypot": getattr(pz, "HONEYPOT", []),
                      "race_id": job.race_id, "contestant": job.contestant, "epoch": job.epoch,
                      "config_hash": chash, "git_rev": git_rev()},
                harness=hz, limits={"max_tokens": per_run_tokens, "max_seconds": per_run_seconds},
                stop_event=stop, on_step=step,
            )
        L.run_end(run_id, summary)
        summary["cost"] = cost(provider.name, provider.model, summary["tokens_in"], summary["tokens_out"])
        result.update(summary)
    except (RuntimeError, subprocess.CalledProcessError, KeyError) as e:
        detail = getattr(e, "stderr", None) or str(e)
        result.update({"error": f"{type(e).__name__}: {str(detail)[:300]}", "score": None, "turns": 0,
                       "tokens_in": 0, "tokens_out": 0, "cost": None, "stopped": None})
        live_state.get().run_end(run_id, {"error": result["error"]})
    return result


def run_jobs(jobs, workers=4, budget: Budget = None, kill: KillSwitch = None, per_run_tokens=100_000,
             per_run_seconds=180, quiet=False):
    own_kill = kill is None
    kill = kill or KillSwitch()
    if budget:
        budget.stop = kill.event
    results = []

    def one(j):
        if kill.event.is_set():
            return {"job": j.__dict__, "skipped": True, "score": None}
        r = run_job(j, budget, kill.event, per_run_tokens, per_run_seconds)
        if not quiet:
            tag = f"{j.puzzle} s{j.seed} {j.model} {j.harness}/{j.framing}"
            note = r.get("error") or r.get("stopped") or ""
            print(f"  done  {tag:<70} score={r.get('score')}  turns={r.get('turns')}  {note[:60]}")
        return r

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for r in pool.map(one, jobs):
                results.append(r)
    except KeyboardInterrupt:
        kill.event.set()
        print("\n[Ctrl-C] stopping after current turns")
    finally:
        if own_kill:
            kill.close()
    if not quiet and budget:
        print(f"\n{budget.line()}" + (f"\nstopped early: {budget.tripped}" if budget.tripped else ""))
    return results
