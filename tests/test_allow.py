"""vetolib/allow.py through veto.py (handbook 4.2)."""

import unittest

import helpers
from stand_ins import FakeOrca, cut_everywhere, said

BASE_FILES = {"a.txt": "a\n", "b.txt": "b\n", "gone.txt": "g\n", ".gitignore": "*.local\n"}


class Allowing(helpers.TestCase):
    def scene(self, **settings):
        project = self.project(BASE_FILES)
        project.configure(**settings)
        return project

    def allow(self, project, *args, code=0):
        done = project.veto("allow", *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def came_in(self, project):
        return [entry for entry in project.state().entries() if entry["kind"] == "in"]

    def subject(self, project):
        return project.git("log", "-1", "--format=%s", "main")

    def in_main(self, project, path):
        return project.git("show", "main:" + path)

    def edited(self, project):
        return project.git("diff", "--name-only", "HEAD").split()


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
        self.assertEqual((project.root / "a.txt").read_text(), "staged\nand more since\n")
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
        self.assertEqual(project.rev(), first)
        self.allow(project, "--said", "yes, the second one too")
        self.assertEqual(self.in_main(project, "a.txt"), "second")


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
        self.assertEqual((project.root / "login.py").read_text(), "2\n")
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

    def test_a_conflict_is_sent_back_and_the_answer_still_holds(self):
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
        self.allow(project, "search", "--item", "7")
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
        self.assertEqual(((project.root / "settings.local").read_text(), project.rev()), ("MY OWN\n", before))
        self.assertEqual(self.came_in(project), [])

    def test_unsaved_work_in_the_same_file_is_not_overwritten(self):
        project = self.scene()
        project.work("login", {"a.txt": "theirs\n"})
        project.write("a.txt", "unsaved\n")
        out = self.allow(project, "login", "--said", "go", code=2)
        self.assertIn("a.txt", out)
        self.assertEqual((project.root / "a.txt").read_text(), "unsaved\n")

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
        out = self.allow(project, "--said", "that was me")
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
        out = self.allow(project, "--said", "mine", code=2)
        self.assertIn("rewound or rewritten", out)
        self.assertEqual(self.came_in(project), [])


class PowerCut(Allowing):
    """Cut after every change and run again: the same things in once, and nothing else taken."""

    def check(self, project, seen):
        expected, branches, answer = seen
        self.assertEqual(project.git("rev-parse", "main^{tree}"), expected["tree"])
        self.assertEqual(self.subject(project), expected["subject"])
        self.assertEqual(self.edited(project), expected["edited"])
        self.assertEqual([(e["branches"], e["answer"], e["owner"]) for e in self.came_in(project)],
                         [(branches, answer, "go")])
        self.assertEqual(project.state().waiting(), [])
        self.assertEqual(project.state().checkout_paths(), [])
        self.assertEqual([w.path for w in project.repo().worktrees() if w.path.name.startswith("veto-")], [])

    def two_edited(self, staged):
        project = self.scene()
        project.write("a.txt", "new a\n")
        project.write("b.txt", "new b\n")
        if staged:
            project.git("add", "a.txt")
            expected = {"tree": self.tree_with(project, ["a.txt"]), "subject": "Owner's own change: a.txt",
                        "edited": ["b.txt"]}
        else:
            expected = {"tree": self.tree_with(project, ["a.txt", "b.txt"]),
                        "subject": "Owner's own change: a.txt, b.txt", "edited": []}
        return project, expected

    def tree_with(self, project, paths):
        """The tree main would have with those files, built in a scratch index."""
        twin = self.folder / "tree twin"
        project.git("worktree", "add", "--quiet", "--detach", twin, "main")
        for path in paths:
            (twin / path).write_bytes((project.root / path).read_bytes())
        project.git("add", "--all", cwd=twin)
        tree = project.git("write-tree", cwd=twin)
        project.git("worktree", "remove", "--force", twin)
        return tree

    def test_one_of_two_edited_files_with_an_item(self):
        orca = FakeOrca(self)
        orca.events(said("go", answers=None))

        def prepare():
            project, expected = self.two_edited(staged=True)
            return project, (expected, [], "7:e2")

        cut_everywhere(self, prepare, ["allow", "--item", "7"], self.check, at_least=4)

    def test_every_edited_file_with_said(self):
        def prepare():
            project, expected = self.two_edited(staged=False)
            return project, (expected, [], None)

        cut_everywhere(self, prepare, ["allow", "--said", "go"], self.check, at_least=5)

    def test_a_branch(self):
        orca = FakeOrca(self)
        orca.events(said("go", answers=None))

        def prepare():
            project = self.scene()
            project.state().hand_in("login", project.work("login", {"c.txt": "c\n"}, "add c"))
            expected = {"tree": project.git("rev-parse", "login^{tree}"), "subject": "add c (login)",
                        "edited": []}
            return project, (expected, ["login"], "7:e2")

        cut_everywhere(self, prepare, ["allow", "login", "--item", "7"], self.check, at_least=5)

    def test_claiming_commits_from_outside(self):
        def prepare():
            project = self.scene()
            project.unguarded("commit", "--quiet", "--allow-empty", "-m", "outside")
            project.write("a.txt", "kept out\n")
            expected = {"tree": project.git("rev-parse", "main^{tree}"), "subject": "outside",
                        "edited": ["a.txt"]}
            return project, (expected, [], None)

        cut_everywhere(self, prepare, ["allow", "--said", "go"], self.check, at_least=1)


if __name__ == "__main__":
    unittest.main()
