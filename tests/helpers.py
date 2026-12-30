"""Shared by all tests: real Git and the real hook, in a throwaway world with its own HOME.

Import this first. It replaces HOME and TMPDIR (on Windows USERPROFILE, TEMP and TMP too) and drops
every GIT_* variable except GIT_DEFAULT_REF_FORMAT, so nothing of this computer's Git settings
reaches a test. It also sets AGENT_VETO_RELEASES_URL to a blank, so that no test goes online.

The tests run on Linux, macOS and native Windows; what differs between them is named here.
"""

import atexit
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "agent-veto"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SKILL / "scripts"))

from vetolib import osutil  # noqa: E402
from vetolib.repo import Repo  # noqa: E402
from vetolib.state import State  # noqa: E402

WINDOWS = os.name == "nt"


def remove_tree(path):
    """Remove `path` and all in it, as far as that can be done. On Windows also Git's read-only objects,
    which stop shutil.rmtree there."""
    osutil.rmtree(path, ignore_errors=True)


WORLD = Path(tempfile.mkdtemp(prefix="veto-tests-")).resolve()
atexit.register(remove_tree, WORLD)
HOME, TMP = WORLD / "home", WORLD / "tmp"
HOME.mkdir()
TMP.mkdir()
(HOME / ".gitconfig").write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n", encoding="utf-8")
for _name in list(os.environ):
    if _name.startswith("GIT_") and _name != "GIT_DEFAULT_REF_FORMAT":
        del os.environ[_name]
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), TMPDIR=str(TMP),
                  GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
if WINDOWS:  # what Windows and programs other than Git ask for the home and the temporary folder
    os.environ.update(USERPROFILE=str(HOME), TEMP=str(TMP), TMP=str(TMP))
# Nowhere to look for updates, whatever the shell of whoever runs the tests says: a test that looks for them sets an
# address of its own. A blank, not nothing: Windows hands no empty variable on.
os.environ["AGENT_VETO_RELEASES_URL"] = " "
tempfile.tempdir = None  # read TMPDIR again

# Put together here so that this repository never holds anything that looks like a key.
FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def command(*words):
    """A command line for the shell that runs veto's test and setup commands: sh, or cmd.exe on Windows."""
    return " ".join(osutil.quote(str(word)) for word in words)


def python_command(code, *words):
    """command() that runs the Python `code`, which holds no double quote and no % sign: cmd.exe reads
    both. The `words` are in sys.argv[1:]."""
    return command(sys.executable, "-B", "-c", code, *words)


def link_folder(target, link):
    """Give the folder `target` the second name `link`: a symbolic link, or on Windows, where making one needs a
    privilege that users seldom have, a junction."""
    if WINDOWS:
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link)


def present(path):
    """A command that succeeds if there is a file `path`, as `test -f` does in sh."""
    return python_command("import os, sys; sys.exit(not os.path.isfile(sys.argv[1]))", path)


def missing(path):
    """A command that succeeds if there is no file `path`, as `test ! -f` does in sh."""
    return python_command("import os, sys; sys.exit(os.path.isfile(sys.argv[1]))", path)


def to_be_stopped():
    """What subprocess.Popen() needs so that interrupt() reaches the process as Ctrl-C or `kill` would."""
    if WINDOWS:  # a group of its own, or Ctrl-Break would stop the tests too
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    # A test that runs in the background of a shell is started with Ctrl-C ignored, and so is its child.
    return {"preexec_fn": lambda: signal.signal(signal.SIGINT, signal.SIG_DFL)}


def interrupt(process, number=signal.SIGINT):
    """Tell a process that was started with to_be_stopped() to stop: with the signal `number`, or on
    Windows, which cannot send one process a signal, with Ctrl-Break."""
    process.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else number)


def _read(data):
    """What Git wrote, as text=True reads it, but as UTF-8 whatever the computer's own encoding is."""
    return data.decode("utf-8", "surrogateescape").replace("\r\n", "\n").replace("\r", "\n")


def python(code, *args, **options):
    """Start another Python that can import vetolib and these helpers. Returns the Popen."""
    paths = os.pathsep.join([str(SKILL / "scripts"), str(Path(__file__).parent)])
    return subprocess.Popen([sys.executable, "-c", code, *map(str, args)], encoding="utf-8", errors="replace",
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
        """Standard output, stripped of final newlines; with check=False the CompletedProcess.

        `input` goes in as it is, in UTF-8: as text, Windows would end each line with two bytes, which
        neither git update-ref nor a hook takes.
        """
        done = subprocess.run(["git", *map(str, args)], cwd=cwd or self.root, capture_output=True,
                              input=None if input is None else input.encode("utf-8", "surrogateescape"))
        done.stdout, done.stderr = _read(done.stdout), _read(done.stderr)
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
        """Write .shared_agent/config.toml; `settings` replace the defaults. A dict, such as lead or policy, is
        a table of its own; writers, advisers and rules are tables that repeat."""
        agent = [{"agent": "claude", "model": "some-model", "effort": "high"}]
        values = {"base": "main", "test": [], "test_minutes": 1, "language": "English",
                  "writers": agent, "advisers": agent, **settings}
        repeated = {name: values.pop(name) for name in ("writers", "advisers", "rules") if name in values}
        single = {name: values.pop(name) for name in list(values) if isinstance(values[name], dict)}
        lines = ["%s = %s" % (name, json.dumps(value)) for name, value in values.items()]
        for header, entry in [*(("[%s]" % name, entry) for name, entry in single.items()),
                              *(("[[%s]]" % name, entry) for name, entries in repeated.items() for entry in entries)]:
            lines.append(header)
            lines += ["%s = %s" % (key, json.dumps(value)) for key, value in entry.items()]
        self.write(".shared_agent/config.toml", "\n".join(lines) + "\n")
        exclude = self.root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        with open(exclude, "a", encoding="utf-8", newline="\n") as file:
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
                              cwd=cwd or self.root, encoding="utf-8", errors="replace", capture_output=True,
                              stdin=subprocess.DEVNULL)


class TestCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="case "))
        self.addCleanup(remove_tree, self.folder)

    def project(self, files=None, door=True):
        return Project(self.folder, files, door)
