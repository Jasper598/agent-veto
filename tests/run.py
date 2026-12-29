"""Run the tests, one process per file, side by side.

    python3 tests/run.py [--git <folder with another git>] [test_file.py ...]
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent


def run_file(name, env):
    done = subprocess.run([sys.executable, "-B", "-m", "unittest", name], cwd=TESTS, env=env, text=True,
                          errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL)
    ran = re.search(r"^Ran (\d+) tests?", done.stdout, re.MULTILINE)
    skipped = re.search(r"skipped=(\d+)", done.stdout)
    count = (int(ran[1]) if ran else 0) - (int(skipped[1]) if skipped else 0)
    return name, done.returncode, count, done.stdout


def can_run(git, env):
    """True if the file `git` is what "git" means in `env`, and it says its version."""
    if shutil.which("git", path=env["PATH"]) != str(git):  # not executable: another one would be used
        return False
    try:
        done = subprocess.run([git, "--version"], env=env, capture_output=True, text=True, errors="replace")
    except OSError:
        return False
    return done.returncode == 0 and done.stdout.startswith("git version ")


def main():
    parser = argparse.ArgumentParser(description="Run the tests of agent-veto.")
    parser.add_argument("--git", metavar="DIR", help="use the git in this folder")
    parser.add_argument("files", nargs="*", help="test files to run; all by default")
    args = parser.parse_args()
    os.environ.setdefault("AGENT_VETO_RELEASES_URL", "")  # the tests do not go online to look for updates
    env = dict(os.environ)
    if args.git:
        folder = Path(args.git).resolve()
        if not (folder / "git").is_file():
            parser.error("there is no git in %s" % folder)
        env["PATH"] = str(folder) + os.pathsep + env["PATH"]
        if not can_run(folder / "git", env):
            parser.error("%s cannot be run" % (folder / "git"))
    print(subprocess.run(["git", "--version"], env=env, capture_output=True, text=True).stdout.strip(),
          "/ Python", sys.version.split()[0], "/ refs:", env.get("GIT_DEFAULT_REF_FORMAT", "default"), flush=True)
    names = [Path(f).stem for f in args.files] or sorted(p.stem for p in TESTS.glob("test_*.py"))
    total, failed = 0, []
    with ThreadPoolExecutor(max_workers=max(1, len(names))) as pool:
        for name, code, count, output in pool.map(lambda name: run_file(name, env), names):
            total += count
            if code:
                failed.append(name)
                print(output)
            print("%-4s %s (%d run)" % ("FAIL" if code else "ok", name, count), flush=True)
    if not total:
        print("FAIL no test ran")
    print("%d tests run, %d file(s) failed" % (total, len(failed)))
    return 1 if failed or not total else 0


if __name__ == "__main__":
    sys.exit(main())
