"""Door scenarios, group 3: the self-test, hook folders, an earlier hook, remotes and worktrees."""

import shutil
import unittest

from hook_gate import Gate, scenarios
from vetolib import door


class Setup(Gate):
    def test_the_self_test_is_refused_while_locked_and_main_stays(self):
        project = self.new()
        before = project.rev()
        self.assertTrue(door.probe(project.repo()))
        self.assertEqual(project.rev(), before)

    def test_the_self_test_notices_a_deleted_hook_and_main_stays(self):
        project = self.new()
        self.hook.unlink()
        before = project.rev()
        self.assertFalse(door.probe(project.repo()))
        self.assertEqual(project.rev(), before)

    def test_the_self_test_notices_a_new_hooks_folder_without_the_hook(self):
        project = self.new()
        (project.root / ".husky").mkdir()
        project.git("config", "core.hooksPath", ".husky")
        self.assertFalse(door.probe(project.repo()))

    def test_the_hook_in_the_folder_in_effect_locks_again(self):
        project = self.new()
        (project.root / ".husky").mkdir()
        project.git("config", "core.hooksPath", ".husky")
        shutil.copy(self.hook, project.root / ".husky")
        self.assertTrue(door.probe(project.repo()))
        self.assertStopped(project, "merge", "A")

    def earlier_hook(self):
        project = self.new()
        seen = self.folder / "seen"
        previous = self.hook.with_name("reference-transaction.before-veto")
        previous.write_text('#!/bin/sh\necho "$1 $(wc -l)" >> "%s"\n' % seen, encoding="utf-8")
        previous.chmod(0o755)
        self.approve(project, "A")
        return project, seen

    def test_an_earlier_hook_of_the_same_name_still_runs_and_the_commit_goes_in(self):
        project, seen = self.earlier_hook()
        self.assertMoved(project, "merge", "A", to="A")
        self.assertTrue(seen.exists())

    def test_the_earlier_hook_receives_the_input(self):
        project, seen = self.earlier_hook()
        project.git("merge", "--quiet", "A")
        self.assertIn(["prepared", "1"], [line.split() for line in seen.read_text(encoding="utf-8").splitlines()])

    def test_a_base_called_master_in_a_path_with_spaces_and_chinese_is_locked(self):
        project = self.new("master")
        self.assertRegex(str(project.root), " .*项目")
        self.assertStopped(project, "merge", "A")

    def test_a_base_called_master_lets_the_approved_commit_in(self):
        project = self.new("master")
        self.approve(project, "A")
        self.assertMoved(project, "merge", "A", to="A")

    def with_a_remote_ahead(self):
        project = self.new()
        origin, other = self.folder / "origin.git", self.folder / "other"
        project.git("clone", "--quiet", "--bare", project.root, origin)
        project.git("remote", "add", "origin", origin)
        project.git("clone", "--quiet", origin, other)
        project.commit({"r.txt": "r\n"}, "r", cwd=other)
        project.git("push", "--quiet", "origin", "main", cwd=other)
        project.git("fetch", "--quiet", "origin")
        self.assertEqual(project.git("rev-list", "--count", "main..origin/main"), "1")
        return project

    def test_a_remote_is_not_trusted_by_default(self):
        project = self.with_a_remote_ahead()
        self.assertStopped(project, "pull", "--quiet", "--ff-only", "origin", "main")

    def test_pulling_from_the_trusted_remote_branch_goes_in(self):
        project = self.with_a_remote_ahead()
        project.git("config", "agent-veto.trustRemote", "refs/remotes/origin/main")
        self.assertMoved(project, "pull", "--quiet", "--ff-only", "origin", "main", to="origin/main")

    def test_approvals_survive_git_clean(self):
        project = self.new()
        self.approve(project, "A")
        project.git("clean", "-fdxq")
        self.assertMoved(project, "merge", "A", to="A")

    def in_another_worktree(self):
        project = self.new()
        project.git("checkout", "--quiet", "--detach")
        other = self.folder / "main elsewhere"
        project.git("worktree", "add", "--quiet", other, "main")
        self.assertEqual(project.git("symbolic-ref", "--short", "HEAD", cwd=other), "main")
        return project, other

    def test_merging_in_another_worktree_is_stopped(self):
        project, other = self.in_another_worktree()
        self.assertStopped(project, "merge", "A", cwd=other)

    def test_merging_the_approved_commit_in_another_worktree_goes_in(self):
        project, other = self.in_another_worktree()
        self.approve(project, "A")
        self.assertMoved(project, "merge", "A", cwd=other, to="A")


class Count(unittest.TestCase):
    def test_no_scenario_of_the_group_is_missing(self):
        self.assertEqual(scenarios(Setup), 13)
