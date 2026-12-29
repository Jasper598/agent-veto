"""`veto merge`: what is sent back, and that the others are not held up by it."""

import os
import unittest
from unittest import mock

import helpers
import merge_helpers
from merge_helpers import BROKEN, answers, backs, good, waiting

PRICE = "def discount(rate):\n    return %d * (1 - rate)\n"
KEY_LINE = "KEY = '%s'\n" % helpers.FAKE_KEY

# A computer whose clock is set back: every time it is asked, it is off by the next of the seconds in
# VETO_CLOCK, and by the last of them from then on. Python loads this before veto.
CLOCK = """
import datetime, os
real, off = datetime.datetime, os.environ["VETO_CLOCK"].split()

class Clock(real):
    @classmethod
    def now(cls, tz=None):
        return real.now(tz) + datetime.timedelta(seconds=float(off.pop(0) if len(off) > 1 else off[0]))

datetime.datetime = Clock
"""


class Conflicts(merge_helpers.ShopCase):
    def test_the_later_of_two_changes_to_one_line_goes_back_with_the_file_name(self):
        project = self.shop()
        project.work("x", {"price.py": PRICE % 99, "价格 表.txt": "x\n"})
        project.work("y", {"price.py": PRICE % 98, "价格 表.txt": "y\n"})
        done = self.merge(project, "x", "y", code=1)
        self.assertEqual(answers(done.stdout), {"x": "in", "y": "sent back: conflict with the main branch"})
        back = [e for e in project.state().entries() if e["kind"] == "back"][0]
        self.assertEqual((back["why"], sorted(back["detail"]), back["log"]),
                         ("conflict", ["price.py", "价格 表.txt"], None))
        self.assertIn("  price.py\n", done.stdout)
        self.assertEqual(self.runs(), 1)

        tree = project.worktree("y")
        project.git("merge", "--quiet", "main", cwd=tree, check=False)
        project.commit({"price.py": PRICE % 97, "价格 表.txt": "x and y\n"}, "resolved", cwd=tree)
        self.assertEqual(answers(self.merge(project, "y").stdout), {"y": "in"})

    def test_a_conflict_with_what_is_already_in_main_needs_no_test_run(self):
        project = self.shop()
        project.work("x", {"price.py": PRICE % 99})
        project.work("y", {"price.py": PRICE % 98})
        self.merge(project, "x")
        self.tested.unlink()
        done = self.merge(project, "y", code=1)
        self.assertEqual(answers(done.stdout), {"y": "sent back: conflict with the main branch"})
        self.assertEqual(self.runs(), 0)

    def test_when_the_first_is_bad_the_one_it_collides_with_still_goes_in(self):
        project = self.shop()
        project.work("x", {"price.py": PRICE % 99, **BROKEN})
        project.work("y", {"price.py": PRICE % 98})
        done = self.merge(project, "x", "y", code=1)
        self.assertEqual(answers(done.stdout), {"x": "sent back: tests failed", "y": "in"})
        self.assertEqual(backs(project), [("x", "tests")])
        self.assertEqual((project.root / "price.py").read_text(encoding="utf-8"), PRICE % 98)


class BeforeAnyTest(merge_helpers.ShopCase):
    def refused(self, project, name, why):
        """`veto merge name` sends it back for `why` without running a test. Returns (output, detail)."""
        done = self.merge(project, name, code=1)
        self.assertEqual(answers(done.stdout), {name: "sent back: " + why})
        self.assertEqual(self.runs(), 0)
        self.assertEqual(waiting(project), [])
        return done.stdout, [e for e in project.state().entries() if e["kind"] == "back"][-1]["detail"]

    def test_a_branch_that_does_not_exist(self):
        project = self.shop()
        self.refused(project, "nothing", "no such branch")
        back = project.state().entries()[-1]
        self.assertEqual((back["branch"], back["commit"], back["why"], back["detail"], back["log"]),
                         ("nothing", None, "missing", [], None))

    def test_nothing_stands_in_for_a_branch_of_exactly_that_name(self):
        project = self.shop()
        project.work("x", good("x"))
        project.work("x", {"more.txt": "more\n"})
        project.git("tag", "refs/heads/tagged", "x")
        for name in ("x~1", "tagged"):
            with self.subTest(name=name):
                self.refused(project, name, "no such branch")

    def test_a_workspace_that_is_not_there_is_mentioned_and_does_not_stop_it(self):
        project = self.shop()
        project.work("away", good("away"))
        project.git("branch", "bare", "away")  # never had a workspace
        tree = project.worktree("away")
        tree.rename(self.folder / "unplugged")
        done = self.merge(project, "away")
        self.assertIn("Warning: the workspace of away at %s is not there" % tree, done.stdout)
        self.assertEqual(answers(done.stdout), {"away": "in"})
        self.assertNotIn("Warning", self.merge(project, "bare").stdout)

    def test_a_branch_deleted_while_it_waits_is_withdrawn(self):
        project = self.shop()
        tip = project.work("gone", good("gone"))
        project.state().hand_in("gone", tip)
        project.git("worktree", "remove", project.worktree("gone"))
        project.git("branch", "--quiet", "-D", "gone")
        output, detail = self.refused_without_names(project, "gone", "withdrawn, its branch was deleted")
        self.assertEqual(detail, ["git branch gone %s" % tip])
        back = project.state().entries()[-1]
        self.assertEqual((back["why"], back["commit"], back["log"]), ("withdrawn", tip, None))
        self.assertIn(detail[0], output)
        project.git(*detail[0].split()[1:])  # and this is how it comes back
        self.assertEqual(answers(self.merge(project, "gone").stdout), {"gone": "in"})

    def refused_without_names(self, project, name, why):
        done = self.merge(project, code=1)
        self.assertEqual(answers(done.stdout), {name: "sent back: " + why})
        self.assertEqual((self.runs(), waiting(project)), (0, []))
        return done.stdout, project.state().entries()[-1]["detail"]

    def test_files_that_are_not_committed_are_listed(self):
        project = self.shop()
        project.git("config", "status.showUntrackedFiles", "no")
        project.work("x", good("x"))
        tree = project.worktree("x")
        project.write("x.py", "VALUE = 2\n", cwd=tree)
        project.write("新 file.py", "", cwd=tree)
        project.write("notes.local", "ignored", cwd=tree)
        project.git("mv", "price.py", "cost.py", cwd=tree)
        output, detail = self.refused(project, "x", "uncommitted files")
        self.assertEqual(sorted(detail), ["cost.py", "x.py", "新 file.py"])
        self.assertIn("  新 file.py\n", output)

    def test_a_writer_that_committed_nothing_is_not_told_it_is_in(self):
        project = self.shop()
        project.write("new.py", "", cwd=project.worktree("x"))  # the branch still stands at main
        self.refused(project, "x", "uncommitted files")

    def test_a_key_names_commit_file_and_line_and_is_not_repeated(self):
        project = self.shop()
        tip = project.work("k", {"a.py": "import os\n" + KEY_LINE, ".env": "SECRET=1\n"})
        output, detail = self.refused(project, "k", "looks like a secret")
        self.assertEqual(sorted(detail), ["%s .env environment file" % tip[:12], "%s a.py:2 AWS key" % tip[:12]])
        self.assertNotIn(helpers.FAKE_KEY, output)

    def test_a_key_that_was_committed_and_removed_again(self):
        project = self.shop()
        first = project.work("k", {"a.py": KEY_LINE})
        project.work("k", {"a.py": "KEY = ''\n"})
        _, detail = self.refused(project, "k", "looks like a secret")
        self.assertEqual(detail, ["%s a.py:1 AWS key" % first[:12]])

    def test_a_made_up_key_in_a_file_that_may_hold_one(self):
        project = self.shop(secrets_ok=["tests/fakes/**"])
        project.work("k", {"tests/fakes/key.py": KEY_LINE})
        self.assertEqual(answers(self.merge(project, "k").stdout), {"k": "in"})

    def test_the_others_go_in_with_one_test_run(self):
        project = self.shop()
        project.work("k", {"a.py": KEY_LINE})
        project.work("u", good("u"))
        project.write("u.py", "VALUE = 2\n", cwd=project.worktree("u"))
        project.work("a", good("a"))
        done = self.merge(project, "k", "u", "a", code=1)
        self.assertEqual(answers(done.stdout), {"k": "sent back: looks like a secret",
                                                "u": "sent back: uncommitted files", "a": "in"})
        self.assertEqual(self.runs(), 1)


class ClockSetBack(merge_helpers.ShopCase):
    def clock(self, offsets):
        """Inside this, the veto commands run on the clock that CLOCK makes of `offsets`."""
        folder = self.folder / "clock"
        folder.mkdir(exist_ok=True)
        (folder / "sitecustomize.py").write_text(CLOCK, encoding="utf-8")
        return mock.patch.dict(os.environ, PYTHONPATH=str(folder), VETO_CLOCK=offsets)

    def test_no_answer_depends_on_the_clock_going_forward(self):
        project = self.shop()
        project.work("x", BROKEN)
        with self.clock("10 0"):  # set back between handing in and the answer
            done = self.merge(project, "x", code=1)
        self.assertEqual(answers(done.stdout), {"x": "sent back: tests failed"})
        with self.clock("-10"):  # set back before the same draft is handed in again: it is tested again
            done = self.merge(project, "x", code=1)
        self.assertEqual(answers(done.stdout), {"x": "sent back: tests failed"})
        self.assertEqual(backs(project), [("x", "tests")] * 2)
        project.commit({"check_broken.py": None}, "mend it", cwd=project.worktree("x"))
        with self.clock("-20"):
            self.assertEqual(answers(self.merge(project, "x").stdout), {"x": "in"})


class HandedInAgain(merge_helpers.ShopCase):
    def test_the_same_draft_is_checked_again(self):
        project = self.shop()
        project.work("bad", BROKEN)
        self.merge(project, "bad", code=1)
        runs = self.runs()
        self.merge(project, "bad", code=1)
        self.assertGreater(self.runs(), runs)
        self.assertEqual(backs(project), [("bad", "tests")] * 2)

    def test_a_corrected_draft_gets_a_fresh_answer(self):
        project = self.shop()
        project.work("y", BROKEN)
        self.merge(project, "y", code=1)
        project.work("y", {"check_broken.py": "\n"})
        self.assertEqual(answers(self.merge(project, "y").stdout), {"y": "in"})

    def test_a_cut_between_sending_back_and_leaving_the_queue(self):
        project = self.shop()
        state = project.state()
        tip = project.work("x", good("x"))
        state.hand_in("x", tip)
        state.append("back", branch="x", commit=tip, why="tests", detail=[], log=None)
        done = self.merge(project, code=1)
        self.assertEqual(answers(done.stdout), {"x": "sent back: tests failed"})
        self.assertEqual((self.runs(), waiting(project), backs(project)), (0, [], [("x", "tests")]))


if __name__ == "__main__":
    unittest.main()
