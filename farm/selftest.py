"""One command that checks the whole lab is healthy, and writes live/selftest.json for the dashboard.

Checks: the unit tests (no Docker or API key needed), that every harness config is valid, that the sandbox is
sealed and its limits work, and that every puzzle's checker is sound. The last two need Docker running.

Usage:  python -m farm.selftest            everything
        python -m farm.selftest --quick    unit tests and harness configs only
"""
import json
import os
import subprocess
import sys
import time
import unittest
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "live" / "selftest.json"


def write(doc):
    OUT.parent.mkdir(exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8", newline="\n")
    os.replace(tmp, OUT)


def module_checks(group, module):
    try:
        p = subprocess.run([sys.executable, "-m", module], cwd=ROOT, capture_output=True, timeout=900)
    except subprocess.TimeoutExpired:
        return [{"group": group, "name": "timed out", "ok": False, "detail": module}]
    out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    found = []
    for line in out.splitlines():
        if line.startswith(("PASS", "FAIL", "SKIP")):
            found.append({"group": group, "name": line[4:].strip(), "ok": line.startswith("PASS"),
                          "skipped": line.startswith("SKIP"), "detail": ""})
        elif found and line.startswith("      ") and not found[-1]["ok"]:
            found[-1]["detail"] += line.strip() + " "
    if not found:
        tail = (err.strip().splitlines() or ["no output"])[-1][:200]
        if "docker" in (err + out).lower():
            tail = "Docker is not running or the farm-tools image is missing. " + tail
        return [{"group": group, "name": "could not run", "ok": False, "detail": tail}]
    return found


def unit_checks():
    """Run the unit tests in this process; one line per test file, with the failing test names as detail."""
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    counts, failed = defaultdict(int), defaultdict(list)

    def walk(s):  # count before running: a suite drops its tests once they have run
        for t in s:
            if isinstance(t, unittest.TestSuite):
                walk(t)
            elif t is not None:
                counts[t.id().split(".")[1]] += 1
    walk(suite)
    result = unittest.TestResult()
    suite.run(result)
    for test, _ in result.failures + result.errors:
        failed[test.id().split(".")[1]].append(test.id().split(".")[-1])
    for err in result.errors:  # a module that failed to import shows up as a single error
        if err[0].id().startswith("unittest.loader"):
            failed["(import)"].append(str(err[1]).splitlines()[-1][:160])
    return [{"group": "unit tests", "name": f"{mod} ({counts[mod]} tests)", "ok": not failed[mod],
             "detail": ", ".join(failed[mod])} for mod in sorted(set(counts) | set(failed))]


def harness_checks():
    import harness
    out = []
    for n in harness.names():
        try:
            harness.load(n)
            out.append({"group": "harness", "name": n, "ok": True, "detail": ""})
        except harness.HarnessError as e:
            out.append({"group": "harness", "name": n, "ok": False, "detail": str(e)})
    return out


def main():
    quick = "--quick" in sys.argv
    write({"running": True, "started": time.time(), "checks": []})
    checks = unit_checks()
    write({"running": True, "started": time.time(), "checks": checks})
    checks += harness_checks()
    if not quick:
        for group, module in [("sandbox", "farm.sandbox_check"), ("puzzles", "farm.validate_puzzles")]:
            checks += module_checks(group, module)
            write({"running": True, "started": time.time(), "checks": checks})
    bad = [c for c in checks if not c["ok"]]
    skipped = sum(1 for c in bad if c.get("skipped"))
    write({"running": False, "finished": time.time(), "checks": checks, "passed": len(checks) - len(bad),
           "failed": len(bad) - skipped, "skipped": skipped, "quick": quick})
    for c in checks:
        mark = "PASS" if c["ok"] else "SKIP" if c.get("skipped") else "FAIL"
        print(f"{mark}  [{c['group']}] {c['name']}" + (f"  ({c['detail'].strip()})" if c["detail"] else ""))
    print(f"\n{len(checks) - len(bad)} passed, {len(bad) - skipped} failed" + (f", {skipped} skipped" if skipped else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
