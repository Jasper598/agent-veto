"""vetolib/allow.py through veto.py (handbook 4.2)."""

import shlex
import unittest

import helpers
from allow_scene import Allowing
from stand_ins import FakeOrca, said
from vetolib import osutil


class OwnWork(Allowing):
    def test_a_commit_is_refused_and_allow_lets_the_same_content_in(self):
        project = self.scene()
        project.write("a.txt", "mine\n")
        refused = project.git("commit", "--quiet", "-a", "-m", "mine", check=False)
        self.assertIn("veto allow for the owner's own change", refused.stderr)
        out = self.allow(project, "--said", "that is mine, take it")
        self.assertIn("without a test run", out)
        self.assertEqual(self.in_main(project, "a.txt"), "mine")
        self.assertEqual(self.subject(project), "Owner's own change: a.txt")
        self.assertEqual(project.git("status", "--porcelain"), "")
        [entry] = self.came_in(project)
        self.assertEqual((entry["tested"], entry["owner"], entry["answer"], entry["branches"], entry["outside"]),
                         (False, "that is mine, take it", None, [], False))

    def test_only_what_is_staged_goes_in_when_something_is(self):
        project = self.scene()
        project.write("a.txt", "staged\n")
        project.write("b.txt", "not staged\n")
        project.git("add", "a.txt")
        project.write("a.txt", "staged\nand more since\n")
        out = self.allow(project, "--said", "go")
        self.assertEqual((self.in_main(project, "a.txt"), self.in_main(project, "b.txt")), ("staged", "b"))
        self.assertEqual(self.edited(project), ["a.txt", "b.txt"])
        self.assertEqual((project.root / "a.txt").read_text(encoding="utf-8"), "staged\nand more since\n")
        self.assertIn("Still not committed, and not let in:\n  a.txt\n  b.txt", out)

    def test_every_edited_file_goes_in_and_new_files_are_only_named(self):
        project = self.scene()
        project.write("a.txt", "new a\n")
        (project.root / "gone.txt").unlink()
        project.write("新 文件.txt", "not added\n")
        project.write("secret.local", "private\n")
        out = self.allow(project, "--said", "go")
        self.assertEqual(project.git("ls-tree", "--name-only", "main").split(),
                         [".gitignore", "a.txt", "b.txt"])
        self.assertEqual(self.subject(project), "Owner's own change: a.txt, gone.txt")
        self.assertIn("New files, which are not added for the owner", out)
        self.assertIn("新 文件.txt", out)
        self.assertNotIn("secret.local", out)

    def test_a_long_list_of_names_is_cut_after_three(self):
        project = self.scene()
        for name in ("a.txt", "b.txt", "gone.txt", ".gitignore"):
            project.write(name, "changed\n")
        self.allow(project, "--said", "go")
        self.assertEqual(self.subject(project), "Owner's own change: .gitignore, a.txt, b.txt and 1 more")

    def test_a_file_only_registered_with_add_N_is_new_and_stays_out(self):
        project = self.scene()
        project.write("a.txt", "mine\n")
        project.write("draft.txt", "private\n")
        project.git("add", "--intent-to-add", "draft.txt")
        out = self.allow(project, "--said", "go")
        self.assertEqual(self.subject(project), "Owner's own change: a.txt")
        self.assertNotIn("draft.txt", project.git("ls-tree", "--name-only", "main"))
        self.assertRegex(out, "New files, which are not added for the owner.*:\n  draft.txt")
        self.assertNotIn("not let in:\n  draft.txt", out)

    def test_files_left_by_a_refused_merge_are_not_taken_for_the_owners(self):
        project = self.scene()
        tip = project.work("login", {"login.py": "x\n"})
        before = project.rev()
        refused = project.git("merge", "--quiet", "login", check=False)
        self.assertNotEqual(refused.returncode, 0)
        out = self.allow(project, "--said", "my change", code=2)
        self.assertEqual((project.rev(), self.came_in(project)), (before, []))
        command = "git -C %s read-tree -m -u %s %s" % (osutil.quote(str(project.root)), tip, before)
        self.assertIn(command, out)
        project.git(*shlex.split(command)[1:])
        self.assertEqual(project.git("status", "--porcelain"), "")

    def test_nothing_changed(self):
        project = self.scene()
        project.write("new.txt", "x\n")
        before = project.rev()
        out = self.allow(project, "--said", "go")
        self.assertIn("Nothing to let in", out)
        self.assertIn("new.txt", out)
        self.assertEqual((project.rev(), self.came_in(project)), (before, []))

    def test_main_checked_out_nowhere(self):
        project = self.scene()
        project.git("checkout", "--quiet", "-b", "elsewhere")
        self.assertIn("not checked out anywhere", self.allow(project, "--said", "go"))
        self.assertEqual(self.came_in(project), [])

    def test_a_merge_half_done_stops_it(self):
        project = self.scene()
        project.work("other", {"b.txt": "other\n"})
        project.git("merge", "--no-commit", "--no-ff", "other")
        before = project.rev()
        self.assertIn("merge half done", self.allow(project, "--said", "go", code=2))
        self.assertEqual(project.rev(), before)
        self.assertEqual(project.git("rev-parse", "MERGE_HEAD"), project.rev("other"))

    def test_a_key_is_named_but_let_in(self):
        project = self.scene()
        project.write("a.txt", "key = %s\n" % helpers.FAKE_KEY)
        done = project.veto("allow", "--said", "go")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stderr, r"warning: a\.txt:1 in commit \w+ looks like it holds a secret \(AWS key\)")
        self.assertNotIn(helpers.FAKE_KEY, done.stdout + done.stderr)
        self.assertIn(helpers.FAKE_KEY, self.in_main(project, "a.txt"))

    def test_a_file_that_may_hold_fake_keys_is_not_mentioned(self):
        project = self.scene(secrets_ok=["a.txt"])
        project.write("a.txt", "key = %s\n" % helpers.FAKE_KEY)
        self.assertNotIn("warning", self.allow(project, "--said", "go"))


class OneAnswer(Allowing):
    def test_an_answer_from_an_item_lets_in_one_thing(self):
        project = self.scene()
        orca = FakeOrca(self)
        orca.events(said("go", answers=None))
        project.write("a.txt", "first\n")
        self.allow(project, "--item", "7")
        first = project.rev()

        project.write("a.txt", "second\n")
        out = self.allow(project, "--item", "7")
        self.assertIn("Already let in", out)
        self.assertIn("Still not committed, and not let in:\n  a.txt", out)
        self.assertEqual(project.rev(), first)

        project.work("login", {"login.py": "x\n"})
        self.assertIn("already used", self.allow(project, "login", "--item", "7", code=2))
        self.assertEqual(project.rev(), first)

        self.allow(project, "--said", "and this")
        second = project.rev()
        project.write("a.txt", "third\n")
        self.assertIn("already used", self.allow(project, "--item", "7", code=2))
        self.assertEqual((project.rev(), self.edited(project)), (second, ["a.txt"]))

    def test_the_same_words_again_take_nothing_more(self):
        project = self.scene()
        project.write("a.txt", "first\n")
        self.allow(project, "--said", "go")
        first = project.rev()
        project.write("a.txt", "second\n")
        out = self.allow(project, "--said", "go")
        self.assertIn("Already let in", out)
        self.assertIn("--item", out)
        self.assertIn("quote more of what they said", out)
        self.assertEqual(project.rev(), first)
        self.allow(project, "--said", "yes, the second one too")
        self.assertEqual(self.in_main(project, "a.txt"), "second")


class AfterACut(Allowing):
    def test_the_move_that_was_cut_off_is_reported_and_nothing_else_is_taken(self):
        project = self.scene()
        tip = project.work("login", {"login.py": "x\n"})
        base = project.rev()
        project.state().approve(base, tip, branches=["login"], tested=False, owner="take login",
                                answer=None, outside=False)
        project.git("merge", "--quiet", "--ff-only", "login")  # moved, and the power went before the record
        project.write("a.txt", "mine, for later\n")
        out = self.allow(project, "--said", "when will it be done?")
        self.assertIn("take login", out)
        self.assertIn("login", out)
        self.assertIn("Nothing else was done", out)
        self.assertEqual((project.rev(), self.edited(project)), (tip, ["a.txt"]))
        self.assertEqual([e["owner"] for e in self.came_in(project)], ["take login"])
        self.allow(project, "--said", "when will it be done?")  # the words were not used up

    def test_old_drafts_leave_the_queue_before_the_branch_goes_in(self):
        project = self.scene()
        project.state().hand_in("login", project.work("login", {"login.py": "old\n"}))
        workspace = project.worktree("login")
        project.write("login.py", "rewritten\n", cwd=workspace)
        project.git("commit", "--quiet", "--all", "--amend", "-m", "rewritten", cwd=workspace)
        cut = helpers.python("import os, sys, veto\nfrom vetolib.state import State\n"
                             "append = State.append\n"
                             "def stop(*args, **more):\n    append(*args, **more)\n    os._exit(9)\n"
                             "State.append = stop\n"
                             "veto.main(['-C', sys.argv[1], 'allow', 'login', '--said', 'go'])\n", project.root)
        code, out, error = helpers.finish(cut)
        self.assertEqual(code, 9, out + error)
        self.assertEqual(self.in_main(project, "login.py"), "rewritten")
        self.assertEqual(project.state().waiting(), [])


class Branch(Allowing):
    def test_it_goes_in_without_a_test_and_leaves_the_queue(self):
        project = self.scene(test=["false"])
        older = project.work("login", {"login.py": "1\n"}, "first draft")
        project.state().hand_in("login", older)
        tip = project.work("login", {"login.py": "2\n"}, "add login")
        project.state().hand_in("login", tip)
        other = project.work("other", {"other.py": "x\n"})
        project.state().hand_in("other", other)
        out = self.allow(project, "login", "--said", "take login")
        self.assertIn("without a test run", out)
        self.assertIn("add login (login)", out)
        self.assertEqual(self.subject(project), "add login (login)")
        self.assertEqual((project.root / "login.py").read_text(encoding="utf-8"), "2\n")
        self.assertEqual([e["branch"] for e in project.state().waiting()], ["other"])
        [entry] = self.came_in(project)
        self.assertEqual((entry["branches"], entry["tested"], entry["owner"]), (["login"], False, "take login"))
        self.assertEqual(project.state().checkout_paths(), [])

    def test_a_branch_that_is_in_already(self):
        project = self.scene()
        project.git("branch", "login")
        self.assertIn("login is already in main", self.allow(project, "login", "--said", "go"))
        self.assertEqual(self.came_in(project), [])

    def test_no_such_branch(self):
        self.assertIn("there is no branch nope", self.allow(self.scene(), "nope", "--said", "go", code=2))

    def test_only_the_exact_name_of_a_branch_counts(self):
        project = self.scene()
        project.work("login", {"login.py": "1\n"})
        project.work("login", {"login.py": "2\n"})
        project.git("tag", "release", "login")
        for name in ("login~1", "release"):
            self.assertIn("there is no branch " + name, self.allow(project, name, "--said", "go", code=2))
        self.assertEqual(self.came_in(project), [])

    def test_work_left_uncommitted_is_looked_for_even_when_the_branch_is_in(self):
        project = self.scene()
        project.write("not committed.py", "x\n", cwd=project.worktree("login"))
        out = self.allow(project, "login", "--said", "go", code=2)
        self.assertIn("not committed.py", out)
        self.assertNotIn("already in", out)

    def test_a_workspace_that_is_not_there_is_said_and_does_not_stop_it(self):
        project = self.scene()
        project.work("login", {"login.py": "x\n"})
        project.worktree("login").rename(self.folder / "unplugged")
        out = self.allow(project, "login", "--said", "go")
        self.assertIn("cannot be checked", out)
        self.assertEqual(self.came_in(project)[-1]["branches"], ["login"])

    def test_a_conflict_is_sent_back_and_the_answer_holds_for_that_branch_only(self):
        project = self.scene()
        orca = FakeOrca(self)
        orca.events(said("take it", answers=None))
        project.work("login", {"a.txt": "theirs\n"})
        project.work("search", {"search.py": "x\n"})
        project.write("a.txt", "mine\n")
        self.allow(project, "--said", "mine first")
        before = project.rev()
        out = self.allow(project, "login", "--item", "7", code=1)
        self.assertIn("clashes with main in:\n  a.txt", out)
        self.assertEqual(project.rev(), before)
        back = project.state().entries()[-1]
        self.assertEqual((back["kind"], back["branch"], back["commit"], back["why"], back["detail"], back["log"]),
                         ("back", "login", project.rev("login"), "conflict", ["a.txt"], None))
        self.assertEqual(back["answer"], "7:e2")
        self.assertIn("already used", self.allow(project, "search", "--item", "7", code=2))
        self.assertIn("already used", self.allow(project, "--item", "7", code=2))
        workspace = project.worktree("login")
        project.git("merge", "--quiet", "main", cwd=workspace, check=False)
        project.commit({"a.txt": "both\n"}, "settle the clash", cwd=workspace)
        self.allow(project, "login", "--item", "7")
        self.assertEqual(self.came_in(project)[-1]["answer"], "7:e2")

    def test_work_not_committed_in_its_workspace_stops_it(self):
        project = self.scene()
        project.work("login", {"login.py": "x\n"})
        project.write("half done.py", "y\n", cwd=project.worktree("login"))
        before = project.rev()
        out = self.allow(project, "login", "--said", "go", code=2)
        self.assertIn("half done.py", out)
        self.assertEqual(project.rev(), before)

    def test_a_private_file_of_the_same_name_is_not_overwritten(self):
        project = self.scene()
        project.work("login", {"settings.local": "from the branch\n"})
        project.write("settings.local", "MY OWN\n")
        before = project.rev()
        out = self.allow(project, "login", "--said", "go", code=2)
        self.assertIn("settings.local", out)
        self.assertIn("main was not moved", out)
        self.assertEqual(((project.root / "settings.local").read_text(encoding="utf-8"), project.rev()),
                         ("MY OWN\n", before))
        self.assertEqual(self.came_in(project), [])

    def test_unsaved_work_in_the_same_file_is_not_overwritten(self):
        project = self.scene()
        project.work("login", {"a.txt": "theirs\n"})
        project.write("a.txt", "unsaved\n")
        out = self.allow(project, "login", "--said", "go", code=2)
        self.assertIn("a.txt", out)
        self.assertEqual((project.root / "a.txt").read_text(encoding="utf-8"), "unsaved\n")

    def test_a_key_in_the_branch_is_named_but_let_in(self):
        project = self.scene()
        project.work("login", {"login.py": "%s\n" % helpers.FAKE_KEY})
        out = self.allow(project, "login", "--said", "go")
        self.assertIn("warning: login.py:1", out)
        self.assertEqual(self.came_in(project)[-1]["branches"], ["login"])


class Outside(Allowing):
    def moved_outside(self):
        project = self.scene()
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "a price from somewhere")
        project.work("login", {"login.py": "x\n"}, at="main~1")
        return project

    def test_a_branch_waits_until_those_commits_are_claimed_on_their_own(self):
        project = self.moved_outside()
        out = self.allow(project, "login", "--said", "take login", code=2)
        self.assertIn("a price from somewhere", out)
        self.assertIn("on their own", out)
        self.assertEqual(self.came_in(project), [])

        project.write("a.txt", "not claimed with them\n")
        claimed = project.rev()
        out = self.allow(project, "--said", "that was me", code=2)
        self.assertIn("a price from somewhere", out)
        self.assertIn("claim these commits with veto allow --outside", out)
        self.assertEqual(self.came_in(project), [])
        out = self.allow(project, "--said", "that was me", "--outside")
        self.assertIn("a price from somewhere", out)
        self.assertEqual((project.rev(), self.edited(project)), (claimed, ["a.txt"]))
        [entry] = self.came_in(project)
        self.assertEqual((entry["main"], entry["outside"], entry["tested"], entry["owner"]),
                         (claimed, True, False, "that was me"))

        self.allow(project, "login", "--said", "take login")
        self.assertEqual([(e["branches"], e["outside"]) for e in self.came_in(project)],
                         [([], True), (["login"], False)])

    def test_history_rewritten_outside_cannot_be_claimed(self):
        project = self.scene()
        project.unguarded("commit", "--quiet", "--amend", "--allow-empty", "-m", "rewritten")
        out = self.allow(project, "--said", "mine", "--outside", code=2)
        self.assertIn("rewound or rewritten", out)
        self.assertEqual(self.came_in(project), [])

    def test_outside_with_nothing_from_outside_says_so(self):
        project = self.scene()
        project.write("a.txt", "mine\n")
        self.assertIn("no commits from outside", self.allow(project, "--said", "go", "--outside", code=2))
        self.assertIn("leave out the branch", self.allow(project, "a", "--said", "go", "--outside", code=2))
        self.assertEqual((self.came_in(project), self.edited(project)), ([], ["a.txt"]))


if __name__ == "__main__":
    unittest.main()
