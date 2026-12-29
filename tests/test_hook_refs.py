"""Door scenarios, groups 4 and 5: packing and cleaning refs, and deleting or forcing main.

With reftable Git does not call the hook for `git branch -m` and `-M` (handbook 4.5). There the
scenario is that the next look at the record reports the move.
"""

import unittest

from hook_gate import Gate, scenarios


class Ordinary(Gate):
    """Group 4."""

    def test_packing_all_refs_is_not_in_the_way(self):
        project = self.new()
        self.assertUntouched(project, "pack-refs", "--all", "--prune")

    def test_gc_is_not_in_the_way(self):
        project = self.new()
        project.git("pack-refs", "--all", "--prune")
        self.assertUntouched(project, "gc", "--quiet")

    def packed(self):
        project = self.new()
        project.git("pack-refs", "--all", "--prune")
        project.git("gc", "--quiet")
        if not self.reftable(project):
            self.assertFalse((project.root / ".git/refs/heads/main").exists())
            self.assertIn("refs/heads/main", (project.root / ".git/packed-refs").read_text(encoding="utf-8"))
        return project

    def test_after_packing_an_unapproved_merge_is_stopped(self):
        project = self.packed()
        self.assertStopped(project, "merge", "A")

    def test_after_packing_the_approved_commit_goes_in(self):
        project = self.packed()
        self.approve(project, "A")
        self.assertMoved(project, "merge", "A", to="A")

    def test_amending_the_commit_of_main_is_stopped(self):
        project = self.new()
        self.assertStopped(project, "commit", "--quiet", "--amend", "-m", "x")

    def test_renaming_main_away_is_stopped_or_reported(self):
        project = self.new()
        was = project.rev()
        project.git("checkout", "--quiet", "A")
        if not self.reftable(project):
            self.assertStopped(project, "branch", "-m", "main", "other")
            self.assertIsNone(self.settle(project))
            return
        project.git("branch", "-m", "main", "other")
        outside = self.reported(project)
        self.assertEqual((outside.was, outside.now, outside.forward), (was, None, False))

    def test_work_branches_can_be_made_committed_on_and_deleted(self):
        project = self.new()
        before = project.rev()
        work = self.folder / "work"
        project.git("worktree", "add", "--quiet", "-b", "T9", work, "main")
        project.commit({}, "w", cwd=work)
        project.git("worktree", "remove", work)
        self.assertUntouched(project, "branch", "--quiet", "-D", "T9")
        self.assertEqual(project.rev(), before)

    def test_3000_branches_can_be_updated_at_once(self):
        project = self.new()
        head = project.rev()
        lines = "".join("create refs/heads/x/%d %s\n" % (i, head) for i in range(3000))
        self.assertUntouched(project, "update-ref", "--stdin", input=lines)
        self.assertEqual(len(project.git("for-each-ref", "refs/heads/x/").splitlines()), 3000)


class DeleteOrForce(Gate):
    """Group 5."""

    def test_packing_all_refs_keeps_main(self):
        project = self.new()
        self.assertUntouched(project, "pack-refs", "--all")

    def test_packing_all_refs_twice_keeps_main(self):
        project = self.new()
        project.git("pack-refs", "--all")
        self.assertUntouched(project, "pack-refs", "--all")

    def test_gc_keeps_main(self):
        project = self.new()
        project.git("pack-refs", "--all")
        self.assertUntouched(project, "gc", "--quiet")

    def test_gc_with_prune_now_keeps_main(self):
        project = self.new()
        project.git("pack-refs", "--all")
        self.assertUntouched(project, "gc", "--quiet", "--prune=now")

    def test_maintenance_run_keeps_main(self):
        project = self.new()
        known = project.git("maintenance", "run", "--task=gc", check=False)
        if "is not a git command" in known.stderr or "not a valid task" in known.stderr:
            self.skipTest("this Git has no `git maintenance run --task=gc`")
        self.assertUntouched(project, "maintenance", "run", "--task=gc")

    def stored(self, how):
        """main stored as a loose ref, as a packed one, or as both; branch A checked out."""
        project = self.new()
        reftable = self.reftable(project)
        loose, packed = project.root / ".git/refs/heads/main", project.root / ".git/packed-refs"
        if how == "both" and reftable:
            self.skipTest("reftable keeps no loose or packed ref files")
        if how != "loose":
            project.git("pack-refs", "--all")
        if how == "both":
            project.git("update-ref", "--no-deref", "refs/heads/tmp", "HEAD")
            loose.parent.mkdir(exist_ok=True)
            loose.write_bytes((project.root / ".git/refs/heads/tmp").read_bytes())
        if not reftable:
            listed = packed.exists() and "refs/heads/main\n" in packed.read_text(encoding="utf-8")
            self.assertEqual((loose.exists(), listed), (how != "packed", how != "loose"))
        project.git("checkout", "--quiet", "A")
        return project

    def delete(self, how):
        project = self.stored(how)
        self.assertStopped(project, "branch", "-D", "main")

    def delete_ref(self, how):
        project = self.stored(how)
        self.assertStopped(project, "update-ref", "-d", "refs/heads/main")

    def force(self, how):
        project = self.stored(how)
        self.assertStopped(project, "branch", "-f", "main", "A")

    def rename_over(self, how):
        project = self.stored(how)
        if not self.reftable(project):
            self.assertStopped(project, "branch", "-M", "A", "main")
            return
        was, a = project.rev(), project.rev("A")
        project.git("branch", "-M", "A", "main")
        outside = self.reported(project)
        self.assertEqual((outside.was, outside.now, outside.forward), (was, a, True))
        self.assertEqual(outside.commits, [(a, "A")])

    def test_branch_delete_of_a_loose_main_is_stopped(self):
        self.delete("loose")

    def test_update_ref_delete_of_a_loose_main_is_stopped(self):
        self.delete_ref("loose")

    def test_branch_force_of_a_loose_main_is_stopped(self):
        self.force("loose")

    def test_renaming_a_branch_over_a_loose_main_is_stopped_or_reported(self):
        self.rename_over("loose")

    def test_branch_delete_of_a_packed_main_is_stopped(self):
        self.delete("packed")

    def test_update_ref_delete_of_a_packed_main_is_stopped(self):
        self.delete_ref("packed")

    def test_branch_force_of_a_packed_main_is_stopped(self):
        self.force("packed")

    def test_renaming_a_branch_over_a_packed_main_is_stopped_or_reported(self):
        self.rename_over("packed")

    def test_branch_delete_of_a_loose_and_packed_main_is_stopped(self):
        self.delete("both")

    def test_update_ref_delete_of_a_loose_and_packed_main_is_stopped(self):
        self.delete_ref("both")

    def test_branch_force_of_a_loose_and_packed_main_is_stopped(self):
        self.force("both")

    def test_renaming_a_branch_over_a_loose_and_packed_main_is_stopped_or_reported(self):
        self.rename_over("both")

    def merged(self):
        project = self.new()
        self.approve(project, "A")
        project.git("merge", "--quiet", "A")
        self.assertEqual(project.rev(), project.rev("A"))
        return project

    def test_gc_after_a_commit_went_in_succeeds(self):
        self.assertUntouched(self.merged(), "gc", "--quiet")

    def test_main_still_points_at_what_went_in_after_gc(self):
        project = self.merged()
        project.git("gc", "--quiet")
        self.assertEqual(project.rev(), project.rev("A"))


class Count(unittest.TestCase):
    def test_no_scenario_of_the_two_groups_is_missing(self):
        self.assertEqual([scenarios(Ordinary), scenarios(DeleteOrForce)], [8, 19])
