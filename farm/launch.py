"""One command to run the farm: check it can run, run an experiment, build the report, optionally publish it.

Usage:  python -m farm.launch --check                 only check Docker, image and API key
        python -m farm.launch                         small experiment with Haiku, then report.html
        python -m farm.launch --publish               ...and push the report to GitHub Pages
        python -m farm.launch --mock                  scripted agents, no API key or cost (Docker still needed)
        python -m farm.launch --publish -- --puzzles all --seeds 1-3 --max-usd 0.5
Everything after -- goes to farm.experiment.
On Windows, when the Docker engine is down it starts Docker Desktop first (see farm/docker_up.py).
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.providers import make
from farm import docker_up
from farm.common import load_env

DEFAULT = ["--puzzles", "inventory_audit,fix_bug_hard,config_precedence", "--seeds", "1-3", "--max-usd", "0.5"]


def ok(label, good, fix=""):
    print(f"{'  ok ' if good else 'STOP '} {label}" + ("" if good else f"\n       {fix}"))
    return good


def preflight(model):
    quiet = lambda *c: subprocess.run(c, capture_output=True).returncode == 0
    docker = docker_up.engine_up()
    if not docker and os.name == "nt":
        print("  ..  Docker engine is down, starting Docker Desktop")
        docker = docker_up.ensure(log=lambda line: print("      " + line))
    if not ok("Docker engine is running", docker, "Start Docker Desktop (python -m farm.docker_up) and wait until it is running."):
        return False
    if not ok("farm-tools image exists", quiet("docker", "image", "inspect", "farm-tools"), "Run: docker build -t farm-tools docker"):
        return False
    if model.startswith("mock"):
        return True
    load_env()
    try:
        make(model).chat("Reply with the single word ok.", [{"role": "user", "content": "ok?"}], [])
        return ok(f"API key works for {model}", True)
    except KeyError as e:
        return ok(f"API key for {model}", False, f"Add {e.args[0]} to .env")
    except RuntimeError as e:
        return ok(f"API key works for {model}", False, str(e)[:200])


def main():
    argv, extra = sys.argv[1:], []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--publish", action="store_true", help="push the redacted report to GitHub Pages (public)")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--model", default="claude-haiku-5-5")
    a = ap.parse_args(argv)
    model = "mock:3:0.5:1" if a.mock else a.model

    if not preflight(model):
        print("\nnot launched")
        return 1
    if a.check:
        return 0
    py = [sys.executable, "-m"]
    subprocess.run(py + ["farm.experiment", "--models", model] + (extra or DEFAULT), cwd=ROOT, check=True)
    subprocess.run(py + ["analyze.view"] + (["--mock"] if a.mock else []), cwd=ROOT, check=True)
    print(f"\nlocal report: {ROOT / 'report.html'}")
    if a.publish:
        if a.mock:
            print("mock runs are not published (the public report hides them)")
        return subprocess.run(py + ["farm.publish"], cwd=ROOT).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
