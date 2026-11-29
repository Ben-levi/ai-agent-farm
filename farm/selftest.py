"""One command that checks the whole lab is healthy, and writes live/selftest.json for the dashboard.

Checks: sandbox is sealed, every puzzle's checker is sound, provider adapters build correct requests,
and the statistics helpers behave. Needs Docker running for the first two.

Usage:  python -m farm.selftest
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from analyze.stats import bootstrap_ci, noise_floor, paired_diff

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "live" / "selftest.json"


def write(doc):
    OUT.parent.mkdir(exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8", newline="\n")
    os.replace(tmp, OUT)


def module_checks(group, module):
    try:
        p = subprocess.run([sys.executable, "-m", module], cwd=ROOT, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return [{"group": group, "name": "timed out", "ok": False, "detail": module}]
    found = []
    for line in p.stdout.splitlines():
        if line.startswith(("PASS", "FAIL")):
            found.append({"group": group, "name": line[4:].strip(), "ok": line.startswith("PASS"), "detail": ""})
        elif found and line.startswith("      ") and not found[-1]["ok"]:
            found[-1]["detail"] += line.strip() + " "
    if not found:
        tail = (p.stderr.strip().splitlines() or ["no output"])[-1][:200]
        if "docker" in p.stderr.lower() or "docker" in p.stdout.lower():
            tail = "Docker is not running or the farm-tools image is missing. " + tail
        return [{"group": group, "name": "could not run", "ok": False, "detail": tail}]
    return found


def stats_checks():
    out = []

    def check(name, ok):
        out.append({"group": "statistics", "name": name, "ok": bool(ok), "detail": ""})

    vals = [0.0, 1.0] * 10
    ci = bootstrap_ci(vals)
    check("bootstrap interval is repeatable and brackets the mean", ci == bootstrap_ci(vals) and ci[0] < 0.5 < ci[1])
    check("bootstrap needs at least 2 values", bootstrap_ci([1.0]) is None)
    d = paired_diff({i: 0.2 for i in range(12)}, {i: 0.9 for i in range(12)})
    check("paired test sees a clear improvement", d and d["mean_diff"] > 0.6 and d["ci"][0] > 0 and d["wins"] == 12)
    same = paired_diff({i: 0.5 for i in range(8)}, {i: 0.5 for i in range(8)})
    check("paired test reports no difference as ties", same and same["ties"] == 8 and same["mean_diff"] == 0)
    nf = noise_floor([("a", 1.0), ("a", 0.0), ("b", 0.5), ("b", 0.5)])
    check("noise floor measures spread across repeats", nf and abs(nf[0] - 0.25) < 1e-9 and nf[1] == 2)
    check("noise floor unknown without repeats", noise_floor([("a", 1.0)]) is None)
    return out


def main():
    write({"running": True, "started": time.time(), "checks": []})
    checks = []
    for group, module in [("sandbox", "farm.sandbox_check"), ("puzzles", "farm.validate_puzzles"),
                          ("adapters", "farm.adapter_test")]:
        checks += module_checks(group, module)
        write({"running": True, "started": time.time(), "checks": checks})
    checks += stats_checks()
    bad = [c for c in checks if not c["ok"]]
    write({"running": False, "finished": time.time(), "checks": checks, "passed": len(checks) - len(bad), "failed": len(bad)})
    for c in checks:
        print(f"{'PASS' if c['ok'] else 'FAIL'}  [{c['group']}] {c['name']}" + (f"  ({c['detail'].strip()})" if c["detail"] else ""))
    print(f"\n{len(checks) - len(bad)} passed, {len(bad)} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
