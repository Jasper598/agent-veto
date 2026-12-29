"""Run veto.py, count its changes, and lose power right after the nth one.

    CUT_AFTER=n CUT_STEPS=<file> python3 cut_after.py <arguments of veto>

Every change is noted in CUT_STEPS as soon as it is made; CUT_AFTER=0 never cuts. A change is: a
file or folder made, renamed, replaced or removed (writing a state file, dropping from the queue;
the temporary file that is made before it takes its name counts on its own),
a line added to the record, a Git command that writes (making and removing a temporary checkout
among them), and the start and the end of a test command. Exit code 9 means the power was cut,
which stops the test commands too; anything else is veto's own.
"""

import contextlib
import os
import signal
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "agent-veto" / "scripts"))

import veto  # noqa: E402
from vetolib import proc  # noqa: E402
from vetolib.state import State  # noqa: E402

left = int(os.environ["CUT_AFTER"])
notes = os.open(os.environ["CUT_STEPS"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
running = []  # the test commands


def changed(what):
    global left
    os.write(notes, (what + "\n").encode())
    left -= 1
    if not left:
        stopped, running[:] = list(running), []  # their end is no change any more
        for process in stopped:
            if os.name == "nt":
                proc.kill_group(process)  # as veto stops them: Windows has no groups to signal
            else:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
        os._exit(9)


def git_command(command):
    """"git <name>" for a Git command that changes something, else None."""
    # On Windows veto names Git by the whole path of git.exe.
    if not isinstance(command, list) or os.path.basename(command[0]).lower() not in ("git", "git.exe"):
        return None
    words = command[1:]
    while words[0] in ("-c", "--no-optional-locks", "--literal-pathspecs"):
        words = words[2 if words[0] == "-c" else 1:]
    if words[0] == "config":
        return None if "--get" in words else "git config"
    if words[0] == "worktree":
        return "git worktree " + words[1] if words[1] in ("add", "remove", "prune") else None
    if words[0] == "read-tree" and "-n" in words:
        return None
    writes = ("add", "commit-tree", "hash-object", "merge", "mktree", "read-tree", "update-index",
              "update-ref", "write-tree")
    return "git " + words[0] if words[0] in writes else None


def count(owner, name, describe):
    """Call changed() after every call of owner.name that describe() gives words for."""
    real = getattr(owner, name)

    def and_count(*args, **options):
        result = real(*args, **options)
        what = describe(*args, **options)
        if what:
            changed(what)
        return result

    setattr(owner, name, and_count)


def of_path(name, which):
    """Words for a file operation: its name and the folder it happened in."""
    return lambda *args, **options: "%s %s" % (name, os.path.basename(os.path.dirname(os.fspath(args[which]))))


def new_file(path, flags, *args, **options):
    """Words for a file that has just been made, except where Python tries out the temporary folder."""
    path = os.fspath(path)
    if flags & os.O_CREAT and flags & os.O_EXCL and \
            os.path.normcase(os.path.dirname(path)) != os.path.normcase(os.environ["TMPDIR"]):
        return "new file " + os.path.basename(os.path.dirname(path))
    return None


count(os, "open", new_file)
for name, which in (("mkdir", 0), ("unlink", 0), ("rmdir", 0), ("replace", 1), ("rename", 1)):
    count(os, name, of_path(name, which))
count(State, "append", lambda state, kind, **fields: "record " + kind)
count(subprocess, "run", lambda command, *args, **options: git_command(command))

# The test commands are the only ones veto starts through a shell.
start = subprocess.Popen.__init__


def started(self, *args, **options):
    start(self, *args, **options)
    if options.get("shell"):
        running.append(self)
        changed("test command started")


subprocess.Popen.__init__ = started
for name in ("poll", "wait"):
    def ended(self, *args, real=getattr(subprocess.Popen, name), **options):
        code = real(self, *args, **options)
        if code is not None and self in running:
            running.remove(self)
            changed("test command ended")
        return code

    setattr(subprocess.Popen, name, ended)

sys.exit(veto.main(sys.argv[1:]))
