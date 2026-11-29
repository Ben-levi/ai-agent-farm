"""Small, dependency-free statistics for judging whether a difference between harnesses is real.

Bootstrap confidence intervals, paired comparisons by (puzzle, seed), and the rerun noise floor.
The random seed is fixed so the same data always gives the same interval.
"""
import random
from collections import defaultdict
from statistics import mean, pstdev


def bootstrap_ci(values, n=2000, alpha=0.05, seed=0):
    """95% interval for the mean. Returns (lo, hi), or None with fewer than 2 values."""
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return None
    rng = random.Random(seed)
    means = sorted(mean(rng.choices(vals, k=len(vals))) for _ in range(n))
    return means[int(n * alpha / 2)], means[int(n * (1 - alpha / 2)) - 1]


def paired_diff(a, b, n=2000, seed=0):
    """a, b: {key: score}. Compares only keys present in both.

    Returns {"n", "mean_diff" (b minus a), "ci", "wins" (b better), "losses", "ties"} or None if nothing pairs up.
    A CI that excludes 0 is evidence of a real difference; one that includes 0 means the data cannot tell.
    """
    keys = sorted(set(a) & set(b), key=str)
    if not keys:
        return None
    d = [b[k] - a[k] for k in keys]
    return {"n": len(d), "mean_diff": mean(d), "ci": bootstrap_ci(d, n, seed=seed),
            "wins": sum(x > 1e-9 for x in d), "losses": sum(x < -1e-9 for x in d), "ties": sum(abs(x) <= 1e-9 for x in d)}


def noise_floor(runs):
    """runs: iterable of (job_key, score). Average standard deviation across repeats of the SAME job.

    This is how much a score moves when nothing changed. A harness difference smaller than this is not trustworthy.
    Returns (sd, jobs_with_repeats) or None if no job was repeated.
    """
    by = defaultdict(list)
    for k, s in runs:
        if s is not None:
            by[k].append(s)
    sds = [pstdev(v) for v in by.values() if len(v) > 1]
    return (mean(sds), len(sds)) if sds else None


def fmt_ci(ci, spec=".2f"):
    return "-" if ci is None else f"[{ci[0]:{spec}}, {ci[1]:{spec}}]"
