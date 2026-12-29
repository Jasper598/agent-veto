"""`veto merge` stopping with exit 2: nobody is blamed, and nothing of the owner's is lost."""

import os
import subprocess
import unittest

import helpers
import merge_helpers
from merge_helpers import BROKEN, answers, backs, good, waiting
from vetolib import door, osutil


class NobodyIsBlamed(merge_helpers.ShopCase):
    def stopped(self, project, *names):
        done = self.merge(project, *names, code=2)
        self.assertNotIn("sent back", done.stdout)
        self.assertEqual(backs(project), [])
        self.assert_clean(project)
        return done

    def test_the_tests_fail_on_main_itself(self):
        project = self.shop(files={"check_base.py": "assert False, 'main is broken'\n"})
        before = project.rev()
        project.work("x", good("x"))
        done = self.stopped(project, "x")
        self.assertIn("the tests fail on main itself", done.stderr)
        self.assertIn("main is broken", done.stderr)
        self.assertIn("veto allow <branch>", done.stderr)
        self.assertIn(str(project.root / ".shared_agent" / "logs"), done.stderr)
        self.assertIn("x: still waiting in the queue", done.stdout)
        self.assertEqual((self.runs(), waiting(project), project.rev()), (2, ["x"], before))

        # The owner repairs main, as `veto allow` would; then the waiting change goes in.
        repair = project.work("repair", {"check_base.py": "\n"})
        repo, state = project.repo(), project.state()
        door.land(repo, state, before, repair, ["repair"], False, owner="I fixed the test")
        self.assertEqual(answers(self.merge(project).stdout), {"x": "in"})

    def test_a_service_the_tests_need_is_not_there(self):
        service = self.folder / "service"
        project = self.shop(setup=[helpers.present(service)])
        project.work("a", good("a"))
        project.work("b", good("b"))
        self.stopped(project, "a", "b")
        self.assertEqual(waiting(project), ["a", "b"])
        service.touch()
        self.assertEqual(answers(self.merge(project, "a", "b").stdout), {"a": "in", "b": "in"})

    def test_a_service_that_stops_half_way(self):
        fewer = "import sys; sys.exit(len(open(sys.argv[1]).readlines()) >= 4)"  # gone from the fourth run on
        project = self.shop(setup=[helpers.python_command(fewer, self.folder / "tested commits")])
        project.work("a", good("a"))
        project.work("bad", BROKEN)
        project.work("picture", {"picture.txt": "a drawing\n"})
        done = self.merge(project, "a", "bad", "picture", code=2)
        self.assertIn("main itself", done.stderr)
        # What was settled before is told, and only what was really bad is blamed.
        self.assertEqual(answers(done.stdout), {"a": "in", "bad": "sent back: tests failed",
                                                "picture": "still waiting in the queue"})
        self.assertIn("broken on purpose", done.stdout)
        self.assertEqual((backs(project), waiting(project)), ([("bad", "tests")], ["picture"]))

    def test_an_earlier_refusal_is_not_the_answer_when_this_time_there_was_none(self):
        down = self.folder / "down"
        project = self.shop(setup=[helpers.missing(down)])
        project.work("bad", BROKEN)
        self.merge(project, "bad", code=1)
        down.touch()
        done = self.merge(project, "bad", code=2)
        self.assertEqual(answers(done.stdout), {"bad": "still waiting in the queue"})
        self.assertNotIn("broken on purpose", done.stdout)
        self.assertNotIn("sent back", done.stdout)

    def test_git_cannot_merge(self):
        project = self.shop()
        project.work("x", good("x"))
        project.git("config", "merge.conflictStyle", "no-such-style")
        done = self.stopped(project, "x")
        self.assertIn("no-such-style", done.stderr)
        self.assertEqual((self.runs(), waiting(project)), (0, ["x"]))
        project.git("config", "--unset", "merge.conflictStyle")
        self.assertEqual(answers(self.merge(project, "x").stdout), {"x": "in"})

    def test_main_was_moved_outside_the_door(self):
        project = self.shop()
        project.work("x", good("x"))
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "from somewhere")
        done = self.stopped(project, "x")
        self.assertIn("outside the door", done.stderr)
        self.assertIn("from somewhere", done.stderr)
        self.assertEqual((self.runs(), waiting(project)), (0, ["x"]))

    def test_main_moved_outside_the_door_between_two_rounds(self):
        project = self.shop()
        project.work("a", good("a"))
        project.work("bad", BROKEN)
        project.work("b", good("b"))
        # Runs when the first round moves main, before the second round begins.
        hook = "#!/bin/sh\ngit -c core.hooksPath=/dev/null commit --quiet --allow-empty -m 'slipped in'\n"
        project.write(".git/hooks/post-merge", hook).chmod(0o755)
        done = self.merge(project, "a", "bad", "b", code=2)
        self.assertIn("slipped in", done.stderr)
        self.assertEqual(answers(done.stdout), {"a": "in", "bad": "sent back: tests failed",
                                                "b": "still waiting in the queue"})

    def test_what_got_in_outside_the_door_is_not_reported_as_in(self):
        project = self.shop()
        tip = project.work("x", good("x"))
        project.state().hand_in("x", tip)
        project.unguarded("merge", "--quiet", "--ff-only", "x")
        done = self.stopped(project, "x")
        self.assertEqual(answers(done.stdout), {"x": "still waiting in the queue"})

    def test_a_deleted_main_is_still_what_gets_reported(self):
        project = self.shop()
        project.work("x", good("x"))
        project.unguarded("checkout", "--quiet", "--detach")
        project.unguarded("update-ref", "-d", "refs/heads/main")
        done = self.stopped(project, "x")
        self.assertIn("main is gone", done.stderr)
        self.assertEqual(answers(done.stdout), {"x": "still waiting in the queue"})


class NoVersionIsOpen(merge_helpers.ShopCase):
    def test_nothing_is_queued(self):
        project = self.shop(version=None)
        project.work("x", good("x"))
        done = self.merge(project, "x", "no-such-branch", code=2)
        self.assertIn("no version is open, so veto merge takes nothing in: nothing was queued.", done.stderr)
        self.assertIn("veto start <version>", done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertEqual((waiting(project), backs(project), self.runs()), ([], [], 0))

    def test_what_is_queued_stays_when_the_version_is_released_before_its_turn(self):
        project = self.shop()
        project.work("x", good("x"))
        with project.state().lock():
            process = self.start(project, "x")
            self.queued(process)  # the version was open when it handed in
            project.state().append("release", version="v1", main=project.rev(), owner="go", answer=None,
                                   no_look=True, message="v1")
        out, err = self.end(process, code=2)
        self.assertIn("what is waiting stays in the queue", err)
        self.assertEqual(answers(out), {"x": "still waiting in the queue"})
        self.assertEqual((waiting(project), backs(project), self.runs()), (["x"], [], 0))
        self.assert_clean(project)


class TheOwnersWork(merge_helpers.ShopCase):
    def kept(self, project, path, mine, named=True):
        """`veto merge x` stops, saying why, and the owner's file `path` still holds `mine`."""
        before = project.rev()
        done = self.merge(project, "x", code=2)
        if named:
            self.assertIn(path, done.stderr)
        self.assertEqual((project.root / path).read_text(encoding="utf-8"), mine)
        self.assertEqual((project.rev(), waiting(project), backs(project)), (before, ["x"], []))
        self.assert_clean(project)

    def test_unsaved_edits_stop_it_before_the_tests(self):
        project = self.shop()
        project.work("x", {"price.py": "def discount(rate):\n    return 99 * (1 - rate)\n"})
        project.write("price.py", "MINE\n")
        self.kept(project, "price.py", "MINE\n")
        project.git("add", "price.py")  # staged is no different
        self.kept(project, "price.py", "MINE\n")
        self.assertEqual(self.runs(), 0)
        project.git("reset", "--quiet", "--hard")
        self.assertEqual(answers(self.merge(project).stdout), {"x": "in"})

    def test_an_untracked_file_of_the_same_name_stops_it_before_the_tests(self):
        project = self.shop()
        project.work("x", {"设置.txt": "theirs\n"})
        project.write("设置.txt", "MINE\n")
        self.kept(project, "设置.txt", "MINE\n")
        self.assertEqual(self.runs(), 0)

    def test_an_ignored_file_of_the_same_name_is_not_overwritten(self):
        project = self.shop()
        project.work("x", {"settings.local": "theirs\n"})
        project.write("settings.local", "MINE\n")
        self.kept(project, "settings.local", "MINE\n")  # older Git only sees it when moving main

    def test_edits_that_are_not_in_the_way_stay_and_do_not_stop_it(self):
        project = self.shop(files={"other.txt": "o\n", "touched.txt": "t\n"})
        project.work("x", {"touched.txt": "new\n"})
        project.write("other.txt", "MINE\n")
        os.utime(project.root / "touched.txt", (1000000, 1000000))  # touched, not changed
        self.merge(project, "x")
        self.assertEqual((project.root / "other.txt").read_text(encoding="utf-8"), "MINE\n")
        self.assertEqual((project.root / "touched.txt").read_text(encoding="utf-8"), "new\n")

    def refused_merge(self, project):
        """Somebody merges "banner" into main by hand: the door refuses, the files are there."""
        project.work("banner", {"banner.txt": "sale\n"})
        self.assertNotEqual(project.git("merge", "--quiet", "banner", check=False).returncode, 0)
        self.assertTrue((project.root / "banner.txt").exists())

    def test_what_a_refused_merge_left_is_cleared_with_the_command_it_prints(self):
        project = self.shop()
        self.refused_merge(project)
        project.work("x", {"banner.txt": "another\n"})
        done = self.merge(project, "x", code=2)
        command = "git -C %s read-tree -m -u %s %s" % (
            osutil.quote(str(project.root)), project.rev("banner"), project.rev())
        self.assertIn("banner", done.stderr)
        self.assertIn("\n    %s\n" % command, done.stderr)
        subprocess.run(command, shell=True, check=True)
        self.assertEqual(answers(self.merge(project, "x").stdout), {"x": "in"})

    def test_a_leftover_that_cannot_be_told_apart_is_not_to_be_guessed_at(self):
        project = self.shop()
        self.refused_merge(project)
        project.work("banner", {"banner.txt": "big sale\n"})  # the writer went on
        done = self.merge(project, "banner", code=2)
        self.assertIn("Use only the two commits that the door printed", done.stderr)
        self.assertIn("touch nothing and ask the owner", done.stderr)
        for guess in ("newest", "nothing is lost", "read-tree -m -u %s" % project.rev("banner")):
            self.assertNotIn(guess, done.stderr)

    def test_the_checkout_of_main_is_missing(self):
        project = self.shop()
        project.git("checkout", "--quiet", "-b", "elsewhere")
        linked = self.folder / "on a disk"
        project.git("worktree", "add", "--quiet", linked, "main")
        linked.rename(self.folder / "unplugged")
        project.work("x", good("x"), at="main")
        done = self.merge(project, "x", code=2)
        self.assertIn("is not there", done.stderr)
        self.assertEqual((self.runs(), waiting(project)), (0, ["x"]))


if __name__ == "__main__":
    unittest.main()
