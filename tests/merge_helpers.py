"""Shared by the tests of `veto merge`: a small shop, its full test run, and pipes to time things by."""

import os
import select
import shlex
import subprocess
import sys

import helpers

WAIT = 60  # seconds after which a test gives up instead of hanging

# The project's own tests: every check_*.py has to run through.
FILES = {
    "test_all.py": "import glob, runpy\nfor f in sorted(glob.glob('check_*.py')): runpy.run_path(f)\n",
    "check_base.py": "",
    "price.py": "def discount(rate):\n    return 100 * (1 - rate)\n",
    ".gitignore": "*.local\n",
}
CHECKS = shlex.quote(sys.executable) + " -B test_all.py"
BROKEN = {"check_broken.py": "assert False, 'broken on purpose'\n"}


def good(name):
    """A change that brings a module and a test of it."""
    return {name + ".py": "VALUE = 1\n", "check_%s.py" % name: "import %s\nassert %s.VALUE == 1\n" % (name, name)}


def answers(output):
    """{branch: what the result line says} from the output of `veto merge`."""
    found = {}
    for line in output.split("\n---")[0].splitlines():
        name, colon, words = line.partition(": ")
        if colon and words.startswith(("in", "sent back", "not judged", "still waiting")):
            found[name] = words
    return found


def backs(project):
    """[(branch, why)] of everything that was ever sent back."""
    return [(e["branch"], e["why"]) for e in project.state().entries() if e["kind"] == "back"]


def waiting(project):
    return [e["branch"] for e in project.state().waiting()]


class Pipe:
    """A named pipe between a test and a command that `veto merge` runs.

    The test reads what the command writes, and can tell when every process that held the pipe
    open for writing is gone.
    """

    def __init__(self, path):
        os.mkfifo(path)
        self.quoted = shlex.quote(str(path))
        self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)

    def read(self):
        if not select.select([self.fd], [], [], WAIT)[0]:
            raise AssertionError("nothing came through the pipe %s" % self.quoted)
        return os.read(self.fd, 4096)

    def started(self):
        if self.read() != b"started\n":
            raise AssertionError("the command did not start")

    def gone(self):
        """Returns once no process holds the pipe any more."""
        while self.read():
            pass

    def hang(self):
        """A command that starts a child of its own, says so, and never ends."""
        return "exec 9>%s; sleep 600 & echo started >&9; wait" % self.quoted


class Gate:
    """Holds the first test run still until open() is called."""

    def __init__(self, folder):
        self.ready = Pipe(folder / "ready")
        os.mkfifo(folder / "go")
        self.go = os.open(folder / "go", os.O_RDWR)  # keeps what is written until it is read
        hold = folder / "hold"
        hold.touch()
        self.command = "if rm %s 2>/dev/null; then echo started > %s; read answer < %s; fi" % (
            shlex.quote(str(hold)), self.ready.quoted, shlex.quote(str(folder / "go")))

    def reached(self):
        self.ready.started()

    def open(self):
        os.write(self.go, b"\n")


class ShopCase(helpers.TestCase):
    def shop(self, files=None, setup=(), test=(CHECKS,), version="v1", **settings):
        """A project with tests and the version `version` open (None: none is). Every full run first
        notes the commit it is testing."""
        project = self.project({**FILES, **(files or {})})
        self.tested = self.folder / "tested commits"
        note = "git rev-parse HEAD >> " + shlex.quote(str(self.tested))
        project.configure(setup=[note, *setup], test=list(test), **settings)
        if version:
            project.start_version(version)
        return project

    def runs(self):
        """How many full test runs there were."""
        return len(self.tested.read_text().split()) if self.tested.exists() else 0

    def merge(self, project, *names, code=0):
        done = project.veto("merge", *names)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done

    def start(self, project, *args):
        """`veto merge` in the background."""
        process = subprocess.Popen(
            [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "merge", *args], cwd=project.root,
            text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def queued(self, process):
        """Returns once `process` has handed in and waits for the one that holds the lock."""
        line = process.stderr.readline()
        self.assertIn("waiting for another veto", line)

    def end(self, process, code=0):
        out, err = process.communicate(timeout=WAIT)
        self.assertEqual(process.returncode, code, out + err)
        return out, err

    def assert_clean(self, project):
        """No temporary checkout is left, on record or on disk."""
        self.assertEqual([w.path for w in project.repo().worktrees() if w.path.name.startswith("veto-")], [])
        self.assertEqual(project.state().checkout_paths(), [])
        self.assertEqual(list(helpers.TMP.glob("veto-*")), [])
