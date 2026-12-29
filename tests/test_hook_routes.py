"""Door scenarios, group 6: other ways main could move, lawful operations, and what veto reports."""

import shutil
import subprocess
import unittest

from hook_gate import Gate, scenarios
from vetolib import door


class Routes(Gate):
    def test_updating_through_a_symbolic_ref_to_main_is_stopped(self):
        project = self.new()
        project.git("symbolic-ref", "refs/heads/alias", "refs/heads/main")
        self.assertEqual(project.rev("alias"), project.rev())
        self.assertStopped(project, "update-ref", "refs/heads/alias", "A")

    def git_sees_symbolic_refs(self, project):
        """Whether this Git calls the hook when `git symbolic-ref` writes: asked of a spare repository."""
        spare = self.project(door=False)
        hook = spare.root / ".git/hooks/reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        return spare.git("symbolic-ref", "refs/heads/alias", "refs/heads/main", check=False).returncode != 0

    def test_making_main_a_symbolic_ref_is_stopped_or_reported(self):
        project = self.new()
        project.git("checkout", "--quiet", "--detach")
        was = project.rev()
        if self.git_sees_symbolic_refs(project):
            self.assertStopped(project, "symbolic-ref", "refs/heads/main", "refs/heads/A")
            self.assertIsNone(self.settle(project))
            return
        project.git("symbolic-ref", "refs/heads/main", "refs/heads/A")
        outside = self.reported(project)
        self.assertIn("symbolic ref to refs/heads/A", str(outside))
        self.assertEqual((outside.was, outside.now, outside.forward), (was, project.rev("A"), False))

    def test_a_replace_ref_cannot_pass_one_commit_off_as_another(self):
        project = self.new()
        self.approve(project, "A")
        good, bad = project.rev("A"), project.rev("C")
        project.git("replace", bad, good)
        self.assertEqual(project.git("log", "-1", "--format=%s", bad), "A")
        self.assertStopped(project, "update-ref", "refs/heads/main", bad)
        project.git("replace", "-d", bad)

    def test_trusting_a_local_branch_does_nothing(self):
        project = self.new()
        self.assertStopped(project, "-c", "agent-veto.trustRemote=refs/heads/A", "merge", "--quiet",
                           "--ff-only", "A")

    def test_fetching_a_branch_into_main_is_stopped(self):
        project = self.new()
        self.assertStopped(project, "fetch", "--quiet", ".", "A:main", "--update-head-ok")

    def test_checkout_B_over_main_is_stopped(self):
        project = self.new()
        self.assertStopped(project, "checkout", "--quiet", "-B", "main", "A")

    def test_worktree_add_B_over_main_is_stopped(self):
        project = self.new()
        project.git("checkout", "--quiet", "C")
        self.assertStopped(project, "worktree", "add", "--quiet", "-B", "main", self.folder / "wt", "A")

    def test_fast_import_resetting_main_is_stopped(self):
        project = self.new()
        stream = "reset refs/heads/main\nfrom %s\n\n" % project.rev("A")
        self.assertStopped(project, "fast-import", "--quiet", "--force", input=stream)

    def test_a_batch_with_main_among_other_refs_is_stopped_as_a_whole(self):
        project = self.new()
        project.git("checkout", "--quiet", "-b", "S", "A")
        project.commit({"s.txt": "s\n"}, "s")
        project.git("checkout", "--quiet", "C")
        a = project.rev("A")
        self.assertStopped(project, "update-ref", "--stdin",
                           input="create refs/heads/n1 %s\nupdate refs/heads/main %s\n" % (a, a))
        self.assertEqual(project.git("branch", "--list", "n1"), "")

    def test_husky_main_worktree_is_locked(self):
        project = self.new()
        self.husky(project)
        self.assertStopped(project, "merge", "--quiet", "--ff-only", "A")

    def linked_without_the_hook(self):
        project = self.new()
        self.husky(project)
        linked = self.folder / "wt"
        project.git("worktree", "add", "--quiet", linked, "C")
        self.assertFalse((linked / ".husky").exists())
        return project, linked

    def test_husky_linked_worktree_without_the_hook_is_reported(self):
        project, linked = self.linked_without_the_hook()
        was = project.rev()
        self.assertFalse(door.probe(project.repo(), linked))
        self.assertMoved(project, "update-ref", "refs/heads/main", "A", cwd=linked)
        outside = self.reported(project)
        self.assertEqual((outside.was, outside.now, outside.forward), (was, project.rev("A"), True))
        self.assertEqual(outside.commits, [(project.rev("A"), "A")])

    def test_branches_with_main_in_their_names_are_free(self):
        project = self.new()
        project.git("checkout", "--quiet", "A")
        self.assertUntouched(project, "branch", "main2", "C")
        self.assertUntouched(project, "branch", "feature/main", "C")
        self.assertUntouched(project, "branch", "--quiet", "-D", "main2")

    def test_a_push_from_another_clone_is_stopped(self):
        project = self.new()
        # Git itself refuses a push into the branch that is checked out, before any hook, so main is not checked
        # out here. receive.denyCurrentBranch would not do: on macOS, when the path has letters outside ASCII,
        # Git does not read the settings of the repository that is pushed into.
        project.git("checkout", "--quiet", "--detach")
        clone = self.folder / "clone"
        project.git("clone", "--quiet", ".", clone)
        self.assertStopped(project, "push", "--quiet", "origin", "origin/A:main", cwd=clone)

    def test_stash_and_stash_pop_on_main_work(self):
        project = self.new()
        project.write("readme.txt", "base\ndirty\n")
        self.assertUntouched(project, "stash", "--quiet")
        self.assertEqual((project.root / "readme.txt").read_text(encoding="utf-8"), "base\n")
        self.assertUntouched(project, "stash", "pop", "--quiet")
        self.assertEqual((project.root / "readme.txt").read_text(encoding="utf-8"), "base\ndirty\n")

    def test_notes_tags_and_bisect_on_main_work(self):
        project = self.new()
        self.assertUntouched(project, "notes", "add", "-m", "n")
        self.assertUntouched(project, "tag", "v1")
        self.assertUntouched(project, "bisect", "start")
        self.assertUntouched(project, "bisect", "reset")

    def race(self):
        """An approved and an unapproved move at the same moment."""
        project = self.new()
        self.approve(project, "A")
        # The loser of the race waits for the ref lock instead of giving up on a busy computer.
        project.git("config", "core.filesRefLockTimeout", "30000")
        project.git("config", "reftable.lockTimeout", "30000")
        before = project.rev()
        racers = [subprocess.Popen(["git", *args], cwd=project.root, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
                  for args in (["merge", "--quiet", "--ff-only", "A"], ["update-ref", "refs/heads/main", "C"])]
        for racer in racers:
            racer.wait()
        return project, before

    def test_an_approved_and_an_unapproved_move_at_once_still_move_main(self):
        project, before = self.race()
        self.assertNotEqual(project.rev(), before)

    def test_an_approved_and_an_unapproved_move_at_once_end_at_the_approved_one(self):
        project, _ = self.race()
        self.assertEqual(project.rev(), project.rev("A"))

    def test_deleting_the_last_reflog_entry_moving_main_back_is_reported(self):
        project = self.new()
        base = project.rev()
        self.approve(project, "A")
        project.git("merge", "--quiet", "--ff-only", "A")
        self.assertEqual(self.settle(project)["main"], project.rev("A"))
        project.git("reflog", "delete", "--rewrite", "--updateref", "main@{0}")
        self.assertEqual(project.rev(), base)
        outside = self.reported(project)
        self.assertEqual((outside.was, outside.now, outside.forward), (project.rev("A"), base, False))
        self.assertIn("rewound or rewritten", str(outside))

    def test_MAIN_in_capitals_is_stopped(self):
        project = self.new()
        self.assertStopped(project, "update-ref", "refs/heads/MAIN", "A")

    def several_commits(self):
        project = self.new()
        project.git("checkout", "--quiet", "-b", "top", "A")
        project.commit({"A.txt": "A\ntwo\n"}, "a2")
        project.commit({"A.txt": "A\ntwo\nthree\n"}, "a3")
        project.git("checkout", "--quiet", "main")
        self.assertEqual(project.git("rev-list", "--count", "main..top"), "3")
        self.approve(project, "top")
        return project

    def test_an_approved_branch_of_several_commits_goes_in(self):
        project = self.several_commits()
        self.assertMoved(project, "merge", "--quiet", "--ff-only", "top", to="top")

    def test_all_the_commits_of_that_branch_are_in(self):
        project = self.several_commits()
        project.git("merge", "--quiet", "--ff-only", "top")
        self.assertEqual(project.git("log", "--format=%s", "main").splitlines(), ["a3", "a2", "A", "base"])

    def test_main_worktree_ref_from_the_main_worktree_leaves_main_alone(self):
        project = self.new()
        self.assertUntouched(project, "update-ref", "main-worktree/refs/heads/main", "A")
        self.assertIsNone(self.settle(project))

    def test_main_worktree_ref_from_a_linked_worktree_leaves_main_alone(self):
        project = self.new()
        linked = self.folder / "wt"
        project.git("worktree", "add", "--quiet", linked, "C")
        self.assertUntouched(project, "update-ref", "main-worktree/refs/heads/main", "A", cwd=linked)
        self.assertIsNone(self.settle(project))

    def test_update_ref_of_main_from_a_linked_worktree_is_stopped(self):
        project = self.new()
        linked = self.folder / "wt"
        project.git("worktree", "add", "--quiet", linked, "C")
        self.assertStopped(project, "update-ref", "refs/heads/main", "A", cwd=linked)

    def test_a_commit_the_trusted_remote_branch_has_goes_in(self):
        project = self.new()
        project.git("update-ref", "refs/remotes/origin/main", "A")
        project.git("config", "agent-veto.trustRemote", "refs/remotes/origin/main")
        self.assertMoved(project, "merge", "--quiet", "--ff-only", "A", to="A")

    def test_husky_linked_worktree_is_locked_once_the_hook_is_there(self):
        project, linked = self.linked_without_the_hook()
        (linked / ".husky/_").mkdir(parents=True)
        shutil.copy(project.root / ".husky/_/reference-transaction", linked / ".husky/_")
        self.assertTrue(door.probe(project.repo(), linked))
        self.assertStopped(project, "update-ref", "refs/heads/main", "A", cwd=linked)

    # What veto says about where main stands, after moves of all kinds.

    def test_reported_after_the_hook_was_switched_off_for_one_command(self):
        project = self.new()
        was = project.rev()
        project.unguarded("merge", "--quiet", "--ff-only", "A")
        outside = self.reported(project)
        self.assertEqual((outside.was, outside.now, outside.forward), (was, project.rev("A"), True))
        self.assertEqual(outside.commits, [(project.rev("A"), "A")])

    def test_renaming_a_branch_over_main_is_refused_or_reported(self):
        project = self.new()
        was, a = project.rev(), project.rev("A")
        project.git("checkout", "--quiet", "C")
        project.git("branch", "-M", "A", "main", check=False)
        if not self.reftable(project):
            self.assertEqual(project.rev(), was)
            self.assertIsNone(self.settle(project))
            return
        outside = self.reported(project)
        self.assertEqual((outside.was, outside.now, outside.commits), (was, a, [(a, "A")]))

    def test_nothing_to_report_after_an_approved_merge_with_plain_git(self):
        project = self.new()
        self.approve(project, "A")
        project.git("merge", "--quiet", "--ff-only", "A")
        entry = self.settle(project)
        self.assertEqual((entry["main"], entry["healed"], entry["outside"]), (project.rev("A"), True, False))
        self.assertIsNone(self.settle(project))

    def test_a_merge_commit_of_approved_content_is_refused_and_leaves_nothing_to_report(self):
        project = self.new()
        self.approve(project, "A")
        self.assertStopped(project, "merge", "--quiet", "--no-ff", "-m", "m", "A")
        self.assertIsNone(self.settle(project))

    def test_nothing_to_report_after_a_move_to_what_the_trusted_remote_has(self):
        project = self.new()
        project.git("update-ref", "refs/remotes/origin/main", "A")
        project.git("config", "agent-veto.trustRemote", "refs/remotes/origin/main")
        project.git("merge", "--quiet", "--ff-only", "A")
        entry = self.settle(project)
        self.assertEqual((entry["main"], entry["healed"], entry["outside"]), (project.rev("A"), True, True))

    def test_nothing_to_report_after_gc(self):
        project = self.new()
        project.git("pack-refs", "--all")
        project.git("gc", "--quiet", "--prune=now")
        self.assertIsNone(self.settle(project))

    def test_reported_after_history_was_rewritten_with_the_hook_off(self):
        project = self.new()
        was = project.rev()
        project.unguarded("commit", "--quiet", "--amend", "--allow-empty", "-m", "other")
        outside = self.reported(project)
        self.assertEqual((outside.was, outside.now, outside.forward), (was, project.rev(), False))
        self.assertEqual(outside.commits, [(project.rev(), "other")])

    def test_a_repository_without_agent_veto_is_left_alone(self):
        project = self.new()
        project.git("config", "--unset", "agent-veto.base")
        self.assertMoved(project, "merge", "--quiet", "--ff-only", "A", to="A")

    def shared_folder(self):
        project = self.new()
        shared = self.folder / "global hooks"
        shared.mkdir()
        shutil.copy(self.hook, shared)
        self.hook.unlink()
        project.git("config", "core.hooksPath", shared)
        return project

    def test_a_shared_hooks_folder_locks_a_repository_that_uses_agent_veto(self):
        project = self.shared_folder()
        self.assertStopped(project, "merge", "--quiet", "--ff-only", "A")

    def test_a_shared_hooks_folder_leaves_other_repositories_alone(self):
        project = self.shared_folder()
        project.git("config", "--unset", "agent-veto.base")
        self.assertMoved(project, "merge", "--quiet", "--ff-only", "A", to="A")


class Count(unittest.TestCase):
    def test_no_scenario_of_the_group_is_missing(self):
        self.assertEqual(scenarios(Routes), 36)
