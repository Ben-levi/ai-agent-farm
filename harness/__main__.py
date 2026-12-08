"""Inspect and check harness configs.

Usage:  python -m harness list            names, with a check mark for valid ones
        python -m harness list --json     the same, with each config, for the dashboard
        python -m harness check [NAME...] validate (all when no name); exit code 1 if any is invalid
"""
import json
import sys

from . import FRAMINGS, HarnessError, load, names


def main(argv):
    cmd = argv[0] if argv else "list"
    if cmd == "list":
        rows = []
        for n in names():
            try:
                rows.append({"name": n, "valid": True, "error": None, "config": load(n)})
            except HarnessError as e:
                rows.append({"name": n, "valid": False, "error": str(e), "config": None})
        if "--json" in argv:
            print(json.dumps({"harnesses": rows, "framings": list(FRAMINGS)}, ensure_ascii=False))
        else:
            for r in rows:
                print(f"{'ok ' if r['valid'] else 'BAD'}  {r['name']:<14} {r['error'] or (r['config'].get('notes') or '')}")
        return 0
    if cmd == "check":
        bad = 0
        for n in argv[1:] or names():
            try:
                load(n)
                print(f"ok   {n}")
            except HarnessError as e:
                bad += 1
                print(f"BAD  {n}: {e}")
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
