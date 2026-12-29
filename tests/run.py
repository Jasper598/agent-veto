"""Run the tests, one process per file, side by side.

    python3 tests/run.py [--git <folder with another git>] [test_file.py ...]
    python tests\\run.py ...                                        (on Windows)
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
GIT = "git.exe" if os.name == "nt" else "git"  # what a program that asks Windows for "git" gets
# No test goes online to look for updates, and no address set in the shell of whoever runs the tests reaches one.
# A blank, not nothing: Windows hands no empty variable on.
os.environ["AGENT_VETO_RELEASES_URL"] = " "
# Runs one file as `python -m unittest <file>` does, and says how many tests ran and how many were skipped. A test
# that was skipped as a whole did not run; one of which only some subtests were skipped did.
ONE_FILE = """
import sys, unittest
from unittest.case import _SubTest  # what a skipped subtest is listed as
result = unittest.main(module=None, argv=["python -m unittest", sys.argv[1]], exit=False).result
whole = [test for test, _ in result.skipped if not isinstance(test, _SubTest)]  # tests, or all of a setUpClass
run = result.testsRun - len({test for test in whole if isinstance(test, unittest.TestCase)})
print("\\ncounted: %d run, %d skipped, %d subtests skipped" % (run, len(whole), len(result.skipped) - len(whole)),
      file=sys.stderr)
sys.exit(not result.wasSuccessful() or not result.testsRun)
"""


def run_file(name, env):
    """(name, exit code, (tests run, tests skipped, subtests skipped), output) of the tests in one file."""
    done = subprocess.run([sys.executable, "-B", "-c", ONE_FILE, name], cwd=TESTS, env=env, text=True,
                          errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL)
    counted = re.search(r"^counted: (\d+) run, (\d+) skipped, (\d+) subtests skipped$", done.stdout, re.MULTILINE)
    if not counted:  # the process ended before its tests did
        return name, done.returncode or 1, (0, 0, 0), done.stdout
    return name, done.returncode, tuple(map(int, counted.groups())), done.stdout


def can_run(git, env):
    """True if the file `git` is what "git" means in `env`, and it says its version."""
    found = shutil.which("git", path=env["PATH"])
    if not found or os.path.normcase(found) != os.path.normcase(git):  # not executable: another one would be used
        return False
    try:
        done = subprocess.run([found, "--version"], env=env, capture_output=True, text=True, errors="replace")
    except OSError:
        return False
    return done.returncode == 0 and done.stdout.startswith("git version ")


def main():
    parser = argparse.ArgumentParser(description="Run the tests of agent-veto.")
    parser.add_argument("--git", metavar="DIR", help="use the git in this folder")
    parser.add_argument("files", nargs="*", help="test files to run; all by default")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")  # show what a test printed, whatever the encoding is
    env = dict(os.environ)
    if args.git:
        folder = Path(args.git).resolve()
        if not (folder / GIT).is_file():
            parser.error("there is no %s in %s" % (GIT, folder))
        env["PATH"] = str(folder) + os.pathsep + env["PATH"]
        if not can_run(str(folder / GIT), env):
            parser.error("%s cannot be run" % (folder / GIT))
    # By its full path: Windows would look for "git" on this process's PATH, not on that of `env`.
    git = shutil.which("git", path=env["PATH"])
    if not git:
        parser.error("there is no git on the PATH")
    version = subprocess.run([git, "--version"], env=env, capture_output=True, text=True, errors="replace")
    print(version.stdout.strip(), "/ Python", sys.version.split()[0], "/ %s (os.name %s)" % (sys.platform, os.name),
          "/ refs:", env.get("GIT_DEFAULT_REF_FORMAT", "default"), flush=True)
    names = [Path(f).stem for f in args.files] or sorted(p.stem for p in TESTS.glob("test_*.py"))
    total, skips, parts, failed = 0, 0, 0, []
    with ThreadPoolExecutor(max_workers=max(1, len(names))) as pool:
        for name, code, (run, skipped, subtests), output in pool.map(lambda name: run_file(name, env), names):
            total, skips, parts = total + run, skips + skipped, parts + subtests
            if code:
                failed.append(name)
                print(output)
            print("%-4s %s (%d run%s%s)" % ("FAIL" if code else "ok", name, run,
                                            ", %d skipped" % skipped if skipped else "",
                                            ", %d subtests skipped" % subtests if subtests else ""), flush=True)
    if not total:
        print("FAIL no test ran")
    print("%d tests run, %d skipped%s, %d file(s) failed" %
          (total, skips, ", %d subtests skipped" % parts if parts else "", len(failed)))
    return 1 if failed or not total else 0


if __name__ == "__main__":
    sys.exit(main())
