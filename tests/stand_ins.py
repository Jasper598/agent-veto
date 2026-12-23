"""Shared by test_install, test_allow and test_owner: stand-ins for Orca and the model CLIs,
byte-for-byte snapshots, and running a command with a power cut after each of its changes.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import helpers

CUT_AFTER = Path(__file__).with_name("cut_after.py")
# What git and the hook need, found before any test narrows PATH.
TOOLS = {name: shutil.which(name) for name in ("git", "sh", "cat", "grep", "tr")}


def script(path, text):
    path.write_text("#!/bin/sh\n" + text)
    path.chmod(0o755)
    return path


def only_these_clis(case, *clis):
    """For the rest of `case`, PATH has git, what the hook needs and these model CLIs, nothing else."""
    folder = case.folder / ("bin " + " ".join(clis))
    folder.mkdir()
    for name, target in TOOLS.items():
        (folder / name).symlink_to(target)
    for name in clis:
        script(folder / name, "exit 0\n")
    patch = mock.patch.dict(os.environ, PATH=str(folder))
    patch.start()
    case.addCleanup(patch.stop)


def said(text, event="e2", answers="e1", at=2, actor="owner", kind="commented"):
    data = {"text": text, **({"answers": answers} if answers else {})}
    return {"id": event, "kind": kind, "actor": {"kind": actor}, "data": data, "at": at}


def asked(prompt, event="e1"):
    return {"id": event, "kind": "asked", "actor": {"kind": "agent"}, "at": 1,
            "data": {"ask": {"questions": [{"prompt": prompt}]}}}


class FakeOrca:
    """An `orca` that answers `bot item show` with whatever the test put there."""

    def __init__(self, case):
        self.folder = case.folder / "fake orca"
        self.folder.mkdir()
        self.path = script(self.folder / "orca", 'here=$(dirname "$0")\necho "$@" >> "$here/asked"\n'
                           'cat "$here/reply"\nexit $(cat "$here/code")\n')
        patch = mock.patch.dict(os.environ, ORCA_CLI_COMMAND=str(self.path))
        patch.start()
        case.addCleanup(patch.stop)

    def reply(self, reply, code=0):
        (self.folder / "reply").write_text(reply if isinstance(reply, str) else json.dumps(reply))
        (self.folder / "code").write_text(str(code))

    def events(self, *events):
        self.reply({"ok": True, "result": {"item": {}, "events": list(events)}})

    def calls(self):
        return (self.folder / "asked").read_text().splitlines()


def snapshot(*roots, skip=()):
    """Every file, folder and link under `roots` with its mode and content; names in `skip` left out."""
    found = {}
    for root in roots:
        for folder, folders, files in os.walk(root):
            folders[:] = [name for name in folders if name not in skip]
            for name in folders + [name for name in files if name not in skip]:
                path = Path(folder) / name
                if path.is_symlink():
                    content = os.readlink(path)
                else:
                    content = path.read_bytes() if path.is_file() else None
                found[str(path)] = (path.lstat().st_mode, content)
    return found


def cut_everywhere(case, prepare, args, check, at_least, again=None):
    """Run `veto <args>` on a fresh scene with the power cut after its 1st, 2nd, ... change.

    prepare() makes the scene and returns (project, anything check needs). After each cut the same
    command (or `again`) is run, must succeed, and check(project, that) looks at the result. Without
    `again` the result is also checked once after a run that was not cut.
    """
    step = 0
    while True:
        step += 1
        project, seen = prepare()
        done = subprocess.run([sys.executable, str(CUT_AFTER), *args], cwd=project.root, text=True,
                              capture_output=True, stdin=subprocess.DEVNULL,
                              env={**os.environ, "CUT_AFTER": str(step)})
        if done.returncode != 9:
            break
        with case.subTest(cut_after=step):
            rerun = project.veto(*(again or args))
            case.assertEqual(rerun.returncode, 0, rerun.stdout + rerun.stderr)
            check(project, seen)
    case.assertEqual(done.returncode, 0, done.stdout + done.stderr)
    if not again:
        check(project, seen)
    case.assertGreaterEqual(step - 1, at_least, "the power was cut fewer times than the command has steps")
