"""Door scenarios, groups 1 and 2: without an approval nothing moves main; one approval, one commit."""

import unittest

from hook_gate import Gate, scenarios


class Unapproved(Gate):
    def test_fast_forward_merge_is_stopped(self):
        project = self.new()
        self.assertStopped(project, "merge", "A")

    def test_merge_commit_with_no_verify_is_stopped(self):
        project = self.new()
        self.assertStopped(project, "merge", "--no-ff", "--no-verify", "-m", "m", "A")

    def test_reset_hard_to_a_branch_is_stopped(self):
        project = self.new()
        self.assertStopped(project, "reset", "--quiet", "--hard", "A")

    def test_push_into_main_from_the_same_repository_is_stopped(self):
        project = self.new()
        project.git("checkout", "--quiet", "A")
        self.assertStopped(project, "push", "--quiet", ".", "A:main")

    def test_rebasing_main_onto_a_branch_is_stopped(self):
        project = self.new()
        self.assertStopped(project, "rebase", "--quiet", "A")

    def test_commit_of_a_squash_merge_is_stopped(self):
        project = self.new()
        project.git("merge", "--quiet", "--squash", "A")
        self.assertEqual(project.git("diff", "--cached", "--name-only"), "A.txt")
        self.assertStopped(project, "commit", "--quiet", "-m", "s")

    def test_commit_made_on_main_is_stopped(self):
        project = self.new()
        project.write("readme.txt", "base\nmore\n")
        self.assertStopped(project, "commit", "--quiet", "-a", "-m", "d")


class Approved(Gate):
    def test_the_approved_commit_goes_in(self):
        project = self.new()
        self.approve(project, "A")
        self.assertMoved(project, "merge", "A", to="A")

    def test_a_merge_commit_of_the_approved_commit_is_stopped(self):
        project = self.new()
        self.approve(project, "A")
        self.assertStopped(project, "merge", "--no-ff", "-m", "m", "A")

    def test_a_squash_of_the_approved_commit_is_stopped(self):
        project = self.new()
        self.approve(project, "A")
        project.git("merge", "--quiet", "--squash", "A")
        self.assertStopped(project, "commit", "--quiet", "-m", "s")

    def test_a_commit_added_after_the_approval_is_stopped(self):
        project = self.new()
        self.approve(project, "A")
        project.git("checkout", "--quiet", "A")
        project.commit({"A.txt": "A\nz\n"}, "x")
        project.git("checkout", "--quiet", "main")
        self.assertEqual(project.git("rev-list", "--count", "main..A"), "2")
        self.assertStopped(project, "merge", "A")

    def test_an_approval_is_worthless_once_main_has_moved(self):
        project = self.new()
        self.approve(project, "A")
        self.approve(project, "C")
        self.assertMoved(project, "merge", "--quiet", "A", to="A")
        self.assertStopped(project, "merge", "--no-ff", "-m", "m", "C")

    def test_rebased_and_approved_again_it_goes_in(self):
        project = self.new()
        self.approve(project, "A")
        project.git("merge", "--quiet", "A")
        project.git("checkout", "--quiet", "C")
        project.git("rebase", "--quiet", "main")
        project.git("checkout", "--quiet", "main")
        self.assertEqual(project.git("rev-list", "--count", "main..C"), "1")
        self.approve(project, "C")
        self.assertMoved(project, "merge", "C", to="C")

    def test_moving_main_back_is_stopped(self):
        project = self.new()
        self.approve(project, "A")
        project.git("merge", "--quiet", "A")
        self.assertEqual(project.rev(), project.rev("A"))
        self.assertStopped(project, "reset", "--quiet", "--hard", "HEAD~1")


class Count(unittest.TestCase):
    def test_no_scenario_of_the_two_groups_is_missing(self):
        self.assertEqual([scenarios(Unapproved), scenarios(Approved)], [7, 7])
