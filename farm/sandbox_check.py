"""Verify the sandbox is actually sealed. Run after building the image.

Usage:  python -m farm.sandbox_check
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.sandbox import Sandbox

CHECKS = [
    ("no network", "python -c \"import urllib.request as u; u.urlopen('http://1.1.1.1', timeout=3)\"", False),
    ("not root", "test \"$(id -u)\" != 0", True),
    ("cannot write outside workspace", "touch /etc/x", False),
    ("can write in workspace", "touch /work/ok", True),
    ("no API keys in env", "env | grep -ci -E 'api_key|anthropic|secret|token'", False),
    ("host drives not visible", "test ! -e /mnt/d && test ! -e /d", True),
]

if __name__ == "__main__":
    ok = True
    with tempfile.TemporaryDirectory() as tmp, Sandbox(Path(tmp)) as sb:
        for name, cmd, should_succeed in CHECKS:
            code = sb.exec(cmd)["exit_code"]
            passed = (code == 0) == should_succeed
            ok &= passed
            print(f"{'PASS' if passed else 'FAIL'}  {name}")
    sys.exit(0 if ok else 1)
