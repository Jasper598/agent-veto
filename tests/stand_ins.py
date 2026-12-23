"""Shared by test_install, test_allow and test_owner: stand-ins for Orca and the model CLIs,
byte-for-byte snapshots, and running a command with a power cut after each of its changes.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import traceback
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


def copy_scene(project, folder):
    """A copy at `folder` of `project` and everything beside it, its linked worktrees among them."""
    source = project.root.parent
    shutil.copytree(source, folder, symlinks=True)
    git = folder / project.root.name / ".git"
    # Git and veto name some files by their full path.
    for path in (git / "config", git / "agent-veto" / "installed.json", *git.glob("worktrees/*/gitdir"),
                 *folder.glob("*/.git")):
        if path.is_file():
            path.write_bytes(path.read_bytes().replace(os.fsencode(source), os.fsencode(folder)))
    twin = copy.copy(project)
    twin.root = folder / project.root.name
    return twin


def cut_everywhere(pool, project, args, observe, env, right, differs, again=None, code=0):
    """Count the changes of `veto <args>`, then lose power after each of them in turn.

    `project` is the scene; it stands alone in its folder and stays as it is, every run gets a copy.
    After a cut the same command (or `again`) is run and has to end with `code`. observe(copy, that
    run, veto) tells how things stand as a dict, veto(copy, args) running one more command.
    differs(expected, seen) says what is wrong, or None, `expected` being what a run that was never
    cut left (followed by `again`, if that is given). That run must show what `right` names.

    Returns:
        (the changes of the uncut run, one line for each cut that went wrong)
    """
    scene = project.root.parent

    def environment(twin, **more):
        temporary = twin.root.parent / "tmp"
        temporary.mkdir(exist_ok=True)
        return {**env, "TMPDIR": str(temporary), **more}

    def veto(twin, args):
        return subprocess.run([sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), *args], cwd=twin.root,
                              env=environment(twin), text=True, capture_output=True, stdin=subprocess.DEVNULL)

    def run(step):
        twin = copy_scene(project, scene.with_name("%s %d" % (scene.name, step)))
        notes = scene.with_name("%s %d steps" % (scene.name, step))
        done = subprocess.run([sys.executable, str(CUT_AFTER), *args], cwd=twin.root, text=True,
                              capture_output=True, stdin=subprocess.DEVNULL,
                              env=environment(twin, CUT_AFTER=str(step), CUT_STEPS=str(notes)))
        return twin, done, notes.read_text().splitlines() if notes.exists() else []

    whole, done, steps = run(0)
    if done.returncode != code or not steps:
        raise AssertionError("the run without a cut ended with %d after %d changes:\n%s%s"
                             % (done.returncode, len(steps), done.stdout, done.stderr))
    if again:
        done = veto(whole, again)
        if done.returncode != code:
            raise AssertionError("after the run without a cut: %s%s" % (done.stdout, done.stderr))
    expected = observe(whole, done, veto)
    for name, value in right.items():
        if expected[name] != value:
            raise AssertionError("without a cut, %s is %r instead of %r" % (name, expected[name], value))

    def cut_after(step):
        try:
            twin, done, reached = run(step)
            if done.returncode != 9:
                return "the power was not cut; it ended with %d\n%s%s" % (done.returncode, done.stdout, done.stderr)
            if reached != steps[:step]:
                return "it stopped somewhere else: %s" % reached
            rerun = veto(twin, again or args)
            if rerun.returncode != code:
                return "run again it ended with %d\n%s%s" % (rerun.returncode, rerun.stdout, rerun.stderr)
            return differs(expected, observe(twin, rerun, veto))
        except Exception:
            return traceback.format_exc()

    wrong = pool.map(cut_after, range(1, len(steps) + 1))
    return steps, ["after change %d (%s): %s" % (number, steps[number - 1], text)
                   for number, text in enumerate(wrong, 1) if text]
