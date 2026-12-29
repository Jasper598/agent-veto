"""Shared by all tests: real Git and the real hook, in a throwaway world with its own HOME.

Import this first. It replaces HOME and TMPDIR and drops every GIT_* variable except
GIT_DEFAULT_REF_FORMAT, so nothing of this computer's Git settings reaches a test. It also
sets AGENT_VETO_RELEASES_URL to nothing, if it is not set, so that no test goes online.
"""

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "agent-veto"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SKILL / "scripts"))

from vetolib.repo import Repo  # noqa: E402
from vetolib.state import State  # noqa: E402

WORLD = Path(tempfile.mkdtemp(prefix="veto-tests-")).resolve()
atexit.register(shutil.rmtree, WORLD, ignore_errors=True)
HOME, TMP = WORLD / "home", WORLD / "tmp"
HOME.mkdir()
TMP.mkdir()
(HOME / ".gitconfig").write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n")
for _name in list(os.environ):
    if _name.startswith("GIT_") and _name != "GIT_DEFAULT_REF_FORMAT":
        del os.environ[_name]
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), TMPDIR=str(TMP),
                  GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
os.environ.setdefault("AGENT_VETO_RELEASES_URL", "")  # nowhere to look for updates
tempfile.tempdir = None  # read TMPDIR again

# Put together here so that this repository never holds anything that looks like a key.
FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def python(code, *args, **options):
    """Start another Python that can import vetolib and these helpers. Returns the Popen."""
    paths = os.pathsep.join([str(SKILL / "scripts"), str(Path(__file__).parent)])
    return subprocess.Popen([sys.executable, "-c", code, *map(str, args)], text=True,
                            env={**os.environ, "PYTHONPATH": paths},
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)


def finish(process):
    """Close the standard input of a python() process and wait. Returns (exit code, stdout, stderr)."""
    if not process.stdin.closed:
        process.stdin.close()
    with process.stdout, process.stderr:
        out, err = process.stdout.read(), process.stderr.read()
    return process.wait(), out, err


class Project:
    """A repository in a path with a space and Chinese in it, on branch main, one commit in."""

    def __init__(self, folder, files=None, door=True):
        self.root = Path(tempfile.mkdtemp(prefix="my project 项目 ", dir=folder))
        self.git("init", "--quiet")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.commit(files or {"readme.txt": "base\n"}, "base")
        if door:
            self.lock_door()

    # A failing command raises, so a broken preparation fails the test.
    def git(self, *args, cwd=None, check=True, input=None):
        """Standard output, stripped of final newlines; with check=False the CompletedProcess."""
        done = subprocess.run(["git", *map(str, args)], cwd=cwd or self.root, text=True,
                              errors="surrogateescape", input=input, capture_output=True)
        if not check:
            return done
        if done.returncode:
            raise AssertionError("git %s: %s%s" % (args, done.stderr, done.stdout))
        return done.stdout.rstrip("\n")

    def unguarded(self, *args, cwd=None):
        """Git with the hook switched off: a change from outside the door."""
        return self.git("-c", "core.hooksPath=/dev/null", *args, cwd=cwd)

    def rev(self, name="main"):
        return self.git("rev-parse", "--verify", name + "^{commit}")

    def write(self, path, content, cwd=None):
        target = (cwd or self.root) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode())
        return target

    def commit(self, files, message="change", cwd=None):
        """Write {path: content} (None deletes), add just those, ignored or not, and commit."""
        for path, content in files.items():
            if content is None:
                self.git("rm", "--quiet", "--", path, cwd=cwd)
            else:
                self.write(path, content, cwd)
                self.git("add", "--force", "--", path, cwd=cwd)
        self.git("commit", "--quiet", "--allow-empty", "-m", message, cwd=cwd)
        return self.rev("HEAD") if cwd is None else self.git("rev-parse", "HEAD", cwd=cwd)

    def worktree(self, branch, at="main"):
        """The linked worktree of `branch`, made from `at` if there is none yet."""
        path = self.root.parent / ("%s %s" % (self.root.name, branch.replace("/", "_")))
        if not path.exists():
            self.git("worktree", "add", "--quiet", "-b", branch, path, at)
        return path

    def work(self, branch, files, message=None, at="main"):
        """A writer commits `files` on `branch` in its worktree. Returns the commit."""
        return self.commit(files, message or branch + " work", cwd=self.worktree(branch, at))

    def lock_door(self):
        """What `veto init` does to the door, by hand: hook, setting, first record."""
        hook = self.root / ".git" / "hooks" / "reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        shutil.copyfile(SKILL / "hooks" / "reference-transaction", hook)
        hook.chmod(0o755)
        self.git("config", "agent-veto.base", "main")
        self.state().append("init", main=self.rev())

    def configure(self, **settings):
        """Write .shared_agent/config.toml; `settings` replace the defaults."""
        agent = [{"agent": "claude", "model": "some-model", "effort": "high"}]
        values = {"base": "main", "test": [], "test_minutes": 1, "language": "English",
                  "writers": agent, "advisers": agent, **settings}
        tables = {name: values.pop(name) for name in ("writers", "advisers")}
        lines = ["%s = %s" % (name, json.dumps(value)) for name, value in values.items()]
        for name, entries in tables.items():
            for entry in entries:
                lines.append("[[%s]]" % name)
                lines += ["%s = %s" % (key, json.dumps(value)) for key, value in entry.items()]
        self.write(".shared_agent/config.toml", "\n".join(lines) + "\n")
        exclude = self.root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        with open(exclude, "a") as file:
            file.write(".shared_agent/\n")

    def start_version(self, version="v1"):
        """What `veto start` records: `version` is open, so veto merge takes work for it."""
        self.state().append("start", version=version, owner="start", answer=None, no_look=True)

    def repo(self):
        return Repo(self.root)

    def state(self):
        return State(self.repo())

    def veto(self, *args, cwd=None, skill=SKILL):
        """Run veto.py as a program. Returns the CompletedProcess."""
        return subprocess.run([sys.executable, str(skill / "scripts" / "veto.py"), *map(str, args)],
                              cwd=cwd or self.root, text=True, capture_output=True,
                              stdin=subprocess.DEVNULL)


class TestCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="case "))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def project(self, files=None, door=True):
        return Project(self.folder, files, door)
