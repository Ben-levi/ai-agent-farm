"""Verify the sandbox is actually sealed, and that its safety limits work. Needs Docker and the farm-tools image.

Usage:  python -m farm.sandbox_check
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.sandbox import FILE_CAP_KB, OUTPUT_CAP, Sandbox

COMMANDS = [
    ("no network", "python -c \"import urllib.request as u; u.urlopen('http://1.1.1.1', timeout=3)\"", False),
    ("not root", "test \"$(id -u)\" != 0", True),
    ("cannot write outside workspace", "touch /etc/x", False),
    ("can write in workspace", "touch /work/ok", True),
    ("no API keys in env", "env | grep -ci -E 'api_key|anthropic|secret|token'", False),
    ("host drives not visible", "test ! -e /mnt/c && test ! -e /mnt/d && test ! -e /d", True),
]


def timeout_kills(sb):
    t0 = time.time()
    r = sb.exec("sleep 60", timeout=3)
    return r["exit_code"] == 124 and time.time() - t0 < 30


def leftovers_reaped(sb):
    sb.exec("nohup sleep 300 >/dev/null 2>&1 &")
    probe = ("for p in /proc/[0-9]*; do c=$(tr '\\0' ' ' < $p/cmdline 2>/dev/null); "
             "case \"$c\" in 'sleep 300'*) echo found;; esac; done")
    return "found" not in sb.exec(probe)["stdout"]


def file_cap(sb):
    sb.exec("head -c 210000000 /dev/zero > big.bin")
    size = (sb.workspace / "big.bin").stat().st_size
    sb.exec("rm -f big.bin")
    return size <= FILE_CAP_KB * 1024


def output_cap(sb):
    r = sb.exec("head -c 3000000 /dev/zero | tr '\\0' a")
    return len(r["stdout"].encode()) <= OUTPUT_CAP and "was cut" in r["stderr"]


def utf8_round_trip(sb):
    text = "שלום עולם\nnaïve – café\n"
    sb.write_file("notes/שלום.txt", text)
    return sb.read_file("notes/שלום.txt") == text and (sb.workspace / "notes" / "שלום.txt").read_bytes() == text.encode()


def refuses_outside(sb):
    try:
        sb.write_file("/etc/farm-test", "x")
        return False
    except OSError:
        return True


def missing_read_errors(sb):
    try:
        sb.read_file("does-not-exist.txt")
        return False
    except OSError:
        return True


FUNCTIONS = [("command timeout kills inside the container", timeout_kills),
             ("background processes do not survive a call", leftovers_reaped),
             ("file size is capped", file_cap),
             ("output is capped", output_cap),
             ("files round-trip as UTF-8 (Hebrew)", utf8_round_trip),
             ("write_file refuses paths outside the workspace", refuses_outside),
             ("read_file reports a missing file", missing_read_errors)]


if __name__ == "__main__":
    ok = True
    with tempfile.TemporaryDirectory() as tmp, Sandbox(Path(tmp)) as sb:
        for name, cmd, should_succeed in COMMANDS:
            passed = (sb.exec(cmd)["exit_code"] == 0) == should_succeed
            ok &= passed
            print(f"{'PASS' if passed else 'FAIL'}  {name}")
        for name, fn in FUNCTIONS:
            try:
                passed = bool(fn(sb))
            except Exception as e:  # report, don't crash: one broken check should not hide the others
                passed = False
                name += f" ({type(e).__name__}: {e})"
            ok &= passed
            print(f"{'PASS' if passed else 'FAIL'}  {name}")
    sys.exit(0 if ok else 1)
