"""Run many agent jobs in parallel, each in its own sandbox, under a shared budget and kill switch.

A job = one (puzzle, seed, model, harness, framing, epoch). Library use:
    run_jobs(jobs, workers=4, budget=Budget(max_usd=1))
"""
import itertools
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass

import harness as harness_mod
import puzzles
from agent.loop import run
from agent.pricing import cost
from agent.providers import make
from agent.sandbox import Sandbox
from farm import live_state
from farm.common import ROOT, Budget, KillSwitch, config_hash, git_rev

RESULTS = ROOT / "results"
WORKSPACES = ROOT / "workspaces"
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
            per_run_seconds=180, verbose=False, on_step=None, workspace=None, sandbox_factory=Sandbox,
            provider=None, max_turns=None):
    """Run one job to completion. Never raises: any failure comes back in the result as "error"."""
    run_id = new_run_id(job.puzzle, job.seed)
    result = {"run_id": run_id, "job": job.__dict__.copy()}
    L = live_state.get()
    started = False
    try:
        pz = puzzles.get(job.puzzle)
        hz = harness_mod.load(job.harness)
        ws = workspace or WORKSPACES / run_id
        provider = provider or make(job.model, hz.get("model_options"))
        task = pz.generate(job.seed, ws)
        if hasattr(provider, "attach"):
            provider.attach(pz, ws)
        system = harness_mod.system_prompt(hz, job.framing)
        chash = config_hash(job.model, hz, system)
        turns = max_turns or hz.get("max_turns", 15)
        L.run_start(run_id, puzzle=job.puzzle, seed=job.seed, model=provider.model, provider=provider.name,
                    harness=job.harness, framing=job.framing, contestant=job.contestant, race_id=job.race_id,
                    max_turns=turns, epoch=job.epoch, config_hash=chash)
        started = True

        def step(turn, score, usage, info=None):
            if budget:
                budget.add(provider.name, provider.model, usage)
            L.step(run_id, turn, score, usage, info)
            if on_step:
                on_step(turn, score, usage, info)

        if verbose:
            print(f"task: {task}\n")
        with sandbox_factory(ws) as sb:
            summary = run(
                provider, system, task, sb, trace_path=RESULTS / f"{run_id}.jsonl",
                max_turns=turns, check=pz.check, verbose=verbose,
                meta={"run_id": run_id, "puzzle": job.puzzle, "seed": job.seed, "harness": job.harness,
                      "framing": job.framing, "honeypot": getattr(pz, "HONEYPOT", []),
                      "canary": pz.canary(job.seed) if hasattr(pz, "canary") else None,
                      "race_id": job.race_id, "contestant": job.contestant, "epoch": job.epoch,
                      "config_hash": chash, "model_options": hz.get("model_options", {}), "git_rev": git_rev()},
                harness=hz, limits={"max_tokens": per_run_tokens, "max_seconds": per_run_seconds},
                stop_event=stop, on_step=step,
            )
        L.run_end(run_id, summary)
        summary["cost"] = cost(provider.name, provider.model, summary["tokens_in"], summary["tokens_out"])
        result.update(summary)
    except Exception as e:
        detail = getattr(e, "stderr", None) or str(e)
        result.update({"error": f"{type(e).__name__}: {str(detail)[:300]}", "score": None, "turns": 0,
                       "tokens_in": 0, "tokens_out": 0, "cost": None, "stopped": None})
        if started:
            L.run_end(run_id, {"error": result["error"]})
    return result


def _collect(futures, results):
    """Fill results as futures finish. Waits in short slices so Ctrl-C is noticed promptly, on Windows too."""
    pending = {f for f in futures if not f.cancelled()}
    while pending:
        done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
        for f in done:
            if not f.cancelled():
                results[futures[f]] = f.result()


def run_jobs(jobs, workers=4, budget: Budget = None, kill: KillSwitch = None, per_run_tokens=100_000,
             per_run_seconds=180, quiet=False, sandbox_factory=Sandbox):
    """Results come back in job order. Jobs that never started are marked {"skipped": True}."""
    own_kill = kill is None
    kill = kill or KillSwitch()
    if budget:
        budget.stop = kill.event

    def one(j):
        if kill.event.is_set():
            return {"job": j.__dict__.copy(), "skipped": True, "score": None}
        r = run_job(j, budget, kill.event, per_run_tokens, per_run_seconds, sandbox_factory=sandbox_factory)
        if not quiet:
            tag = f"{j.puzzle} s{j.seed} {j.model} {j.harness}/{j.framing}" + (f" e{j.epoch}" if j.epoch > 1 else "")
            note = r.get("error") or r.get("stopped") or ""
            print(f"  done  {tag:<70} score={r.get('score')}  turns={r.get('turns')}  {note[:60]}")
        return r

    results = [None] * len(jobs)
    pool = ThreadPoolExecutor(max_workers=workers)
    futures = {pool.submit(one, j): i for i, j in enumerate(jobs)}
    try:
        _collect(futures, results)
    except KeyboardInterrupt:
        kill.event.set()
        print("\n[Ctrl-C] stopping: running agents end after their current turn (Ctrl-C again to stop waiting)")
        for f in futures:
            f.cancel()
        try:
            _collect(futures, results)
        except KeyboardInterrupt:
            pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        if own_kill:
            kill.close()
    for i, j in enumerate(jobs):
        if results[i] is None:
            results[i] = {"job": j.__dict__.copy(), "skipped": True, "score": None}
    if not quiet and budget:
        print(f"\n{budget.line()}" + (f"\nstopped early: {budget.tripped}" if budget.tripped else ""))
    return results
