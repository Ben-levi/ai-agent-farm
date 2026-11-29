"""Publish the report online: build a redacted copy into docs/, check it, commit only docs/, and push.

GitHub Pages serves docs/ from the main branch. The page is PUBLIC: anyone with the link can read every transcript in it.

Usage:  python -m farm.publish             build, check, commit docs/, push
        python -m farm.publish --no-push   build and check only
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "index.html"
KEY_PATTERNS = [r"sk-ant-[A-Za-z0-9_\-]{20,}", r"sk-or-[A-Za-z0-9_\-]{20,}", r"gsk_[A-Za-z0-9]{20,}",
                r"AIza[A-Za-z0-9_\-]{30,}", r"gh[pousr]_[A-Za-z0-9]{30,}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"]


def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=check)


def secrets_from_env():
    env = ROOT / ".env"
    if not env.exists():
        return []
    vals = [ln.split("=", 1)[1].strip().strip("\"'") for ln in env.read_text(encoding="utf-8-sig").splitlines()
            if "=" in ln and not ln.startswith("#")]
    return [v for v in vals if len(v) >= 8]


def problems_in(text):
    """Reasons this text must not be published. Never includes the secret itself."""
    out = []
    if any(v in text for v in secrets_from_env()):
        out.append("contains a value from .env")
    if any(re.search(p, text) for p in KEY_PATTERNS):
        out.append("matches an API key pattern")
    if re.search(r"[A-Za-z0-9._%+-]+@(gmail|outlook|hotmail|yahoo)\.com", text):
        out.append("contains a personal email address")
    if re.search(r"[A-Za-z]:(\\\\|/)Users(\\\\|/)", text):
        out.append("contains a local user folder path")
    return out


def pages_url():
    m = re.search(r"github\.com[:/]([^/]+)/([^/\s]+?)(\.git)?\s*$", git("remote", "get-url", "origin", check=False).stdout)
    return f"https://{m.group(1).lower()}.github.io/{m.group(2)}/" if m else None


def main():
    subprocess.run([sys.executable, "-m", "analyze.view", "--public"], cwd=ROOT, check=True)
    (PAGE.parent / ".nojekyll").touch()
    bad = problems_in(PAGE.read_text(encoding="utf-8"))
    if bad:
        PAGE.unlink()
        print("NOT PUBLISHED. The report " + "; ".join(bad) + ". docs/index.html was removed.")
        return 1
    print("check passed: no keys, .env values, personal emails or local user paths")
    if "--no-push" in sys.argv:
        print(f"built {PAGE.relative_to(ROOT)} (not pushed)")
        return 0
    try:
        git("add", "docs/index.html", "docs/.nojekyll")
        if git("diff", "--cached", "--quiet", "--", "docs", check=False).returncode == 0:
            print("nothing new to publish")
        else:
            git("commit", "-m", "Update public report", "--", "docs")  # only docs/, never unrelated edits
            git("push")
            print("pushed")
    except subprocess.CalledProcessError as e:
        print(f"git failed: {(e.stderr or e.stdout).strip()[:400]}")
        return 1
    print(f"online in a minute or two: {pages_url()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
