"""Shared by the tests of init and uninstall: the scene and what they look at."""

import os
from unittest import mock

import helpers
from stand_ins import only_these_clis, script, snapshot

EARLIER = 'echo "$1" >> "$(git rev-parse --git-common-dir)/earlier-ran"\n'


class Installing(helpers.TestCase):
    def setUp(self):
        super().setUp()
        only_these_clis(self, "claude", "codex")
        # Without claude and codex, veto init asks Orca: never the one of a session that runs the tests.
        patch = mock.patch.dict(os.environ, {name: value for name, value in os.environ.items()
                                             if not name.startswith("ORCA_")}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def scene(self, files=None):
        return self.project(files, door=False)

    def init(self, project, code=0, args=("--yes",)):
        done = project.veto("init", *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def uninstall(self, project, args=("--yes",)):
        done = project.veto("uninstall", *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def owned(self, project, *more):
        """What has to be the same after uninstalling: the worktrees, the hooks, exclude and config.

        .git itself is left out apart from those, and so is .shared_agent, which stays.
        """
        git = project.root / ".git"
        found = snapshot(project.root, *more, skip=(".git", ".shared_agent"))
        found.update(snapshot(*(git / name for name in ("hooks", "info") if (git / name).exists()),
                              skip=("earlier-ran",)))
        for path in (git / "hooks", git / "info", git / "config"):
            if path.exists():
                found[str(path)] = (path.stat().st_mode, path.read_bytes() if path.is_file() else None)
        return found

    def exclude(self, project):
        return project.root / ".git/info/exclude"

    def lines(self, project):
        return self.exclude(project).read_text(encoding="utf-8").splitlines()

    def round_trip(self, project, *more):
        """Install twice and uninstall: everything is as before."""
        before = self.owned(project, *more)
        self.init(project)
        self.init(project)
        self.uninstall(project)
        self.assertEqual(self.owned(project, *more), before)
        self.assertFalse((project.root / ".git/agent-veto").exists())

    def messy(self):
        """The scene with the most to do: a hook to rename, husky, two worktrees, files without a newline."""
        project = self.scene()
        linked = project.worktree("login")
        script_at = project.root / ".husky/_/reference-transaction"
        script_at.parent.mkdir(parents=True)
        script(script_at, "exit 0\n")
        (project.root / ".husky/_/.gitignore").write_text("*\n", encoding="utf-8")
        project.git("config", "core.hooksPath", ".husky/_")
        self.exclude(project).write_bytes(b"*.log")
        path = project.root / ".git/config"
        path.write_bytes(path.read_bytes().rstrip(b"\n"))
        return project, linked

    def check_gone(self, project, seen):
        linked, before = seen
        self.assertEqual(self.owned(project, linked), before)
        self.assertFalse((project.root / ".git/agent-veto").exists())
