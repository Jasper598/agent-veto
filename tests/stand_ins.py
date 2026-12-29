"""Shared by test_install, test_allow and test_owner: stand-ins for Orca and the model CLIs,
byte-for-byte snapshots, and running a command with a power cut after each of its changes.
"""

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from pathlib import Path
from unittest import mock

import helpers

CUT_AFTER = Path(__file__).with_name("cut_after.py")
# What git and the hook need, found before any test narrows PATH. On Windows, Git brings its own.
TOOLS = {name: shutil.which(name) for name in (["git"] if helpers.WINDOWS else ["git", "sh", "cat", "grep", "tr"])}

# An `orca` that notes how it was called and answers with what the test put beside it.
ORCA = r'''
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
with open(here / "asked", "a", encoding="utf-8") as asked:
    asked.write(" ".join(sys.argv[1:]) + "\n")
sys.stdout.buffer.write((here / "reply").read_bytes())
sys.exit(int((here / "code").read_text(encoding="utf-8")))
'''


def script(path, text):
    """A sh script at `path`, as a Git hook is on every system: Git for Windows runs hooks with its own sh."""
    path.write_bytes(b"#!/bin/sh\n" + text.encode())
    path.chmod(0o755)
    return path


def program_file(folder, name):
    """The file in `folder` that PATH finds as the program `name`, as program() and quiet() make it."""
    return folder / (name + ".cmd" if helpers.WINDOWS else name)


def program(folder, name, code):
    """A program `name` in `folder` that runs the Python `code`. Returns the file that PATH finds: on
    Windows, which starts neither a file without an ending nor a #! line, a .cmd file that runs name.py."""
    path = program_file(folder, name)
    if helpers.WINDOWS:
        (folder / (name + ".py")).write_text(code, encoding="utf-8")
        path.write_bytes(('@"%s" -B "%%~dp0%s.py" %%*\r\n' % (sys.executable, name)).encode("oem"))
    else:
        path.write_text("#!%s\n%s" % (sys.executable, code), encoding="utf-8")
        path.chmod(0o755)
    return path


def quiet(folder, name):
    """A program `name` in `folder` that does nothing and succeeds."""
    path = program_file(folder, name)
    if not helpers.WINDOWS:
        return script(path, "exit 0\n")
    path.write_bytes(b"@exit /b 0\r\n")
    return path


def only_tools(folder):
    """A PATH with the stand-ins of `folder`, git and what the hook needs, and nothing else."""
    if helpers.WINDOWS:
        # Git's folder itself, which holds no other programs: a link to git.exe alone would take the right
        # to make links, and Git runs the hook with its own sh and tools.
        return str(folder) + os.pathsep + os.path.dirname(TOOLS["git"])
    for name, target in TOOLS.items():
        (folder / name).symlink_to(target)
    return str(folder)


def only_these_clis(case, *clis):
    """For the rest of `case`, PATH has git, what the hook needs and these model CLIs, nothing else."""
    folder = case.folder / ("bin " + " ".join(clis))
    folder.mkdir()
    patch = mock.patch.dict(os.environ, PATH=only_tools(folder))
    for name in clis:
        quiet(folder, name)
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
        self.path = program(self.folder, "orca", ORCA)
        patch = mock.patch.dict(os.environ, ORCA_CLI_COMMAND=str(self.path))
        patch.start()
        case.addCleanup(patch.stop)

    def reply(self, reply, code=0):
        (self.folder / "reply").write_text(reply if isinstance(reply, str) else json.dumps(reply), encoding="utf-8")
        (self.folder / "code").write_text(str(code), encoding="utf-8")

    def events(self, *events):
        self.reply({"ok": True, "result": {"item": {}, "events": list(events)}})

    def calls(self):
        return (self.folder / "asked").read_text(encoding="utf-8").splitlines()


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


def moved(content, source, folder):
    """`content` with the folder `source` put as `folder`, in every way that Git and veto write a path."""
    if not helpers.WINDOWS:
        return content.replace(os.fsencode(source), os.fsencode(folder))
    # Git writes slashes, Windows backslashes, and JSON doubles those. The case of the letters, the drive's
    # among them, does not matter there. One pass, so that no new path is taken for an old one.
    forms = {}
    for write in (str, Path.as_posix, lambda path: json.dumps(str(path), ensure_ascii=False)[1:-1]):
        forms[write(source).encode().lower()] = write(folder).encode()
    pattern = b"|".join(map(re.escape, sorted(forms, key=len, reverse=True)))
    return re.sub(pattern, lambda found: forms[found[0].lower()], content, flags=re.IGNORECASE)


def copy_scene(project, folder):
    """A copy at `folder` of `project` and everything beside it, its linked worktrees among them."""
    source = project.root.parent
    shutil.copytree(source, folder, symlinks=True)
    git = folder / project.root.name / ".git"
    # Git and veto name some files by their full path.
    for path in (git / "config", git / "agent-veto" / "installed.json", *git.glob("worktrees/*/gitdir"),
                 *folder.glob("*/.git")):
        if path.is_file():
            # Written in place: Git hides a .git file on Windows, and a hidden file cannot be made anew there.
            with open(path, "r+b") as file:
                content = moved(file.read(), source, folder)
                file.seek(0)
                file.write(content)
                file.truncate()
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
        if helpers.WINDOWS:
            more = {"TEMP": str(temporary), "TMP": str(temporary), **more}
        return {**env, "TMPDIR": str(temporary), **more}

    def veto(twin, args):
        return subprocess.run([sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), *args], cwd=twin.root,
                              env=environment(twin), encoding="utf-8", errors="replace", capture_output=True,
                              stdin=subprocess.DEVNULL)

    def run(step):
        twin = copy_scene(project, scene.with_name("%s %d" % (scene.name, step)))
        notes = scene.with_name("%s %d steps" % (scene.name, step))
        done = subprocess.run([sys.executable, str(CUT_AFTER), *args], cwd=twin.root, encoding="utf-8",
                              errors="replace", capture_output=True, stdin=subprocess.DEVNULL,
                              env=environment(twin, CUT_AFTER=str(step), CUT_STEPS=str(notes)))
        return twin, done, notes.read_text(encoding="utf-8").splitlines() if notes.exists() else []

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
