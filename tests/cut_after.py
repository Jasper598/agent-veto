"""Run veto.py and lose power right after its nth change: CUT_AFTER=n python3 cut_after.py <arguments>.

A change is a file renamed, replaced or removed, a line added to the record, or a Git command that
writes. Exit code 9 means the power was cut; anything else is veto's own.
"""

import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "agent-veto" / "scripts"))

import veto  # noqa: E402
from vetolib.state import State  # noqa: E402

left = int(os.environ["CUT_AFTER"])


def writes(command, *args, **options):
    """True for the Git commands that change something."""
    if not isinstance(command, list) or command[0] != "git":
        return False
    words = command[1:]
    while words[0] in ("-c", "--no-optional-locks"):
        words = words[2 if words[0] == "-c" else 1:]
    if words[0] == "config":
        return "--get" not in words
    if words[0] == "worktree":
        return words[1] in ("add", "remove")
    return words[0] in ("update-ref", "add", "write-tree", "commit-tree", "merge")


def cut(owner, name, counts=lambda *args, **options: True):
    real = getattr(owner, name)

    def and_count(*args, **options):
        global left
        result = real(*args, **options)
        if counts(*args, **options):
            left -= 1
            if not left:
                os._exit(9)
        return result

    setattr(owner, name, and_count)


for name in ("replace", "rename", "unlink", "rmdir"):
    cut(os, name)
cut(State, "append")
cut(subprocess, "run", writes)
sys.exit(veto.main(sys.argv[1:]))
