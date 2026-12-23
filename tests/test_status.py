"""veto status: what a lead that starts from nothing is told, and what to do next."""

import os
import re
import shlex
import subprocess
import unittest
from unittest import mock

import helpers
import merge_helpers
from merge_helpers import BROKEN, answers, good
from stand_ins import script
from vetolib import install

IDLE = "Nothing is waiting and nothing needs fixing"
NOTHING_BACK = "sent back and not fixed: nothing"


class Status(merge_helpers.ShopCase):
    def status(self, project, code=0):
        done = project.veto("status")
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def listed(self, out):
        """The branches under "sent back and not fixed"."""
        section = out.split("\nsent back and not fixed")[1].split("\nnext:")[0]
        return re.findall(r"(?m)^  (\S+?)(?: at \w+)?: ", section)


class HowThingsStand(Status):
    def test_a_new_installation(self):
        project = self.shop()
        before = project.rev()
        out = self.status(project)
        for line in ("door: locked\n", "main: main is at %s \"base\"" % before[:12],
                     "nothing has come in since veto was installed", "waiting to go in: nothing", NOTHING_BACK,
                     IDLE):
            self.assertIn(line, out)
        self.assertEqual((self.runs(), project.rev()), (0, before))

    def test_waiting_is_what_is_not_in_main_yet(self):
        project = self.shop()
        tip = project.work("search", good("search"), "add search")
        project.state().hand_in("search", tip)
        project.state().hand_in("old", project.rev())  # in main already
        out = self.status(project)
        self.assertRegex(out, r"waiting to go in \(1\):\n  search at %s \"add search\", handed in \d{4}-" % tip[:12])
        self.assertIn("Run veto merge", out)
        self.assertEqual(([e["branch"] for e in project.state().waiting()], self.runs()), (["search", "old"], 0))

    def test_why_a_branch_was_sent_back_and_what_came_in_last(self):
        project = self.shop()
        project.work("fine", good("fine"))
        bad = project.work("bad", BROKEN)
        self.merge(project, "fine", "bad", code=1)
        out = self.status(project)
        self.assertRegex(out, r"last in: fine, on [\d-]+ [\d:]+ UTC, tested\n")
        self.assertIn("  bad at %s: tests failed (" % bad[:12], out)
        self.assertIn("test output: %s" % (project.root / ".shared_agent/logs"), out)
        self.assertIn("Give bad's reason", out)
        self.assertIn("make the tests pass", out)

        # New commits that were not handed in are pointed out; in the queue it is no longer listed.
        fixed = project.work("bad", {"check_broken.py": "\n"})
        out = self.status(project)
        self.assertIn("The branch has changed since (now at %s) and has not been handed in again." % fixed[:12], out)
        self.assertIn("veto merge bad", out)
        project.state().hand_in("bad", fixed)
        self.assertIn(NOTHING_BACK, self.status(project))
        self.merge(project)
        self.assertIn(NOTHING_BACK, self.status(project))

    def test_only_the_last_refusal_of_a_branch_and_none_of_a_branch_that_is_gone(self):
        project = self.shop()
        project.work("x", BROKEN)
        self.merge(project, "x", code=1)
        project.write("loose.txt", "not committed\n", cwd=project.worktree("x"))
        self.merge(project, "x", "no-such-branch", code=1)
        out = self.status(project)
        self.assertEqual(self.listed(out), ["x"])
        self.assertIn("uncommitted files", out)
        self.assertIn("    loose.txt\n", out)
        self.assertNotIn("tests failed", out.split("\nsent back and not fixed")[1])
        project.git("worktree", "remove", "--force", project.worktree("x"))
        project.git("branch", "-D", "x")
        self.assertIn(NOTHING_BACK, self.status(project))

    def test_a_writer_that_committed_nothing_is_still_to_be_fixed(self):
        project = self.shop()
        project.write("new.py", "", cwd=project.worktree("idle"))
        self.merge(project, "idle", code=1)
        self.assertEqual(self.listed(self.status(project)), ["idle"])
        project.work("other", good("other"))
        self.merge(project, "other")  # what it "handed in" is in main, as it was before
        self.assertEqual(self.listed(self.status(project)), ["idle"])
        project.work("idle", good("idle"))
        os.unlink(project.worktree("idle") / "new.py")
        self.merge(project, "idle")
        self.assertIn(NOTHING_BACK, self.status(project))

    def test_a_rewritten_branch_that_got_in(self):
        project = self.shop()
        project.work("x", {"key.txt": helpers.FAKE_KEY + "\n"})
        self.merge(project, "x", code=1)
        tree = project.worktree("x")
        project.git("reset", "--quiet", "--hard", "main", cwd=tree)
        project.commit(good("x"), "without the key", cwd=tree)
        self.merge(project, "x")
        self.assertIn(NOTHING_BACK, self.status(project))

    def test_a_draft_that_came_in_as_part_of_another_branch(self):
        project = self.shop()
        project.work("x", BROKEN)
        self.merge(project, "x", code=1)
        project.work("y", {"check_broken.py": "\n"}, at="x")
        self.merge(project, "y")
        self.assertIn(NOTHING_BACK, self.status(project))


    def test_missed_files_that_are_taken_away_need_nothing_more(self):
        project = self.shop()
        project.write("notes.txt", "", cwd=project.worktree("idle"))
        self.merge(project, "idle", code=1)
        os.unlink(project.worktree("idle") / "notes.txt")
        self.assertIn(NOTHING_BACK, self.status(project))

    def test_missed_files_are_not_forgotten_when_the_commit_came_in_with_another_branch(self):
        project = self.shop()
        project.work("x", good("x"))
        project.write("missed.py", "", cwd=project.worktree("x"))
        self.merge(project, "x", code=1)
        project.work("y", good("y"), at="x")
        self.merge(project, "y")
        self.assertEqual(self.listed(self.status(project)), ["x"])
        tree, away = project.worktree("x"), self.folder / "unplugged"
        tree.rename(away)  # it cannot be asked, so it is not taken for clean
        self.assertEqual(self.listed(self.status(project)), ["x"])
        away.rename(tree)
        os.unlink(tree / "missed.py")
        self.assertIn(NOTHING_BACK, self.status(project))

    def test_a_rewritten_draft_that_came_in_with_another_branch(self):
        project = self.shop()
        project.work("x", {"key.txt": helpers.FAKE_KEY + "\n"})
        self.merge(project, "x", code=1)
        tree = project.worktree("x")
        project.git("reset", "--quiet", "--hard", "main", cwd=tree)
        project.commit(good("x"), "without the key", cwd=tree)
        project.work("y", good("y"), at="x")
        self.merge(project, "y")
        self.assertIn(NOTHING_BACK, self.status(project))

    def test_a_draft_withdrawn_from_the_queue_was_not_sent_back(self):
        project = self.shop()
        tip = project.work("x", good("x"))
        project.state().append("back", branch="x", commit=tip, why="withdrawn", detail=[], log=None)
        self.assertIn(NOTHING_BACK, self.status(project))

    def test_a_queued_branch_that_was_deleted_is_called_withdrawn(self):
        project = self.shop()
        tip = project.work("x", good("x"))
        project.state().hand_in("x", tip)
        project.git("worktree", "remove", project.worktree("x"))
        project.git("branch", "--quiet", "-D", "x")
        out = self.status(project)
        self.assertIn("x at %s" % tip[:12], out)
        self.assertIn("its branch is deleted: that withdraws it", out)


class TheSettings(Status):
    def test_settings_that_cannot_be_used_are_named_and_the_rest_is_still_told(self):
        project = self.shop()
        project.state().hand_in("x", project.work("x", good("x")))
        config = project.root / ".shared_agent/config.toml"
        good_text = config.read_text()
        for text, said in ((good_text.replace('base = "main"', 'base = "other"'), 'base is "other"'),
                           ("test = [", "cannot be read")):
            config.write_text(text)
            out = self.status(project, code=2)
            for part in ("door: locked", "settings: ", said, "waiting to go in (1)", "config.toml"):
                self.assertIn(part, out)


class TheDoor(Status):
    def commands(self, out):
        """The chain of commands that status prints for the owner, as one piece of text."""
        found = re.search(r"(?m)^      git .*(?:(?<=\\)\n      .*)*", out)
        self.assertTrue(found, out)
        return found[0]

    def run_as_printed(self, command):
        """From a folder that has nothing to do with the project."""
        return subprocess.run(command, shell=True, cwd=self.folder, text=True, capture_output=True)

    def moved_back(self, project, out):
        # The yes may come much later: the commands to run are the ones printed then.
        self.assertIn("run veto status again and run what it prints then", out)
        done = self.run_as_printed(self.commands(out))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("door: locked", self.status(project))

    def outside(self, project, files, message="from somewhere"):
        """A commit on main that did not come through the door."""
        for path, content in files.items():
            if content is None:
                project.git("rm", "--quiet", path)
            else:
                project.write(path, content)
                project.git("add", "--force", path)
        project.unguarded("commit", "--quiet", "-m", message)
        return project.rev()

    def test_commits_from_outside_are_listed_and_can_be_undone(self):
        project = self.shop(files={"old.txt": "old\n", "mine.txt": "m\n"})
        project.state().hand_in("x", project.work("x", good("x")))
        was = project.rev()
        outside = self.outside(project, {"old.txt": None, "new.txt": "new\n"})
        project.write("price.py", "MINE\n")
        project.write("mine.txt", "staged\n")
        project.git("add", "mine.txt")
        out = self.status(project, code=2)
        for text in ("door: locked", "moved outside the door", "from somewhere", "main: main is at",
                     "waiting to go in (1)", "veto allow --outside --said", "main was changed outside the door"):
            self.assertIn(text, out)
        chain = self.commands(out)
        self.assertEqual(len(chain.split(" && ")), 3, chain)
        self.assertIn("read-tree -m -u %s %s" % (outside, was), chain)
        self.assertIn("update-ref refs/heads/main %s %s" % (was, outside), chain)
        self.moved_back(project, out)
        self.assertEqual(project.rev(), was)
        self.assertEqual(project.rev("outside-the-door-" + outside[:12]), outside)
        self.assertEqual((project.root / "price.py").read_text(), "MINE\n")
        self.assertEqual(project.git("diff", "--cached", "--name-only"), "mine.txt")
        self.assertEqual((project.root / "old.txt").read_text(), "old\n")
        self.assertFalse((project.root / "new.txt").exists())

    def test_nothing_moves_when_a_command_of_the_chain_cannot_do_its_part(self):
        project = self.shop()
        was = project.rev()
        outside = self.outside(project, {"new.txt": "new\n"})
        name = "outside-the-door-" + outside[:12]
        project.git("branch", name, was)  # the name is taken: the commits are not saved
        chain = self.commands(self.status(project, code=2))
        self.assertNotEqual(self.run_as_printed(chain).returncode, 0)
        self.assertEqual((project.rev(), (project.root / "new.txt").exists()), (outside, True))
        project.git("branch", "-D", name)
        project.write("new.txt", "the owner's\n")  # in the way of taking the files back
        self.assertNotEqual(self.run_as_printed(chain).returncode, 0)
        self.assertEqual((project.rev(), (project.root / "new.txt").read_text()), (outside, "the owner's\n"))
        # Tried again after that was seen to: the branch that now exists is not made a second time.
        project.git("checkout", "--quiet", "--", "new.txt")
        self.moved_back(project, self.status(project, code=2))
        self.assertEqual(project.rev(), was)

    def test_main_that_moved_again_or_a_checkout_that_changed_branch_is_not_rolled_back_wrongly(self):
        project = self.shop()
        was = project.rev()
        self.outside(project, {"new.txt": "new\n"})
        chain = self.commands(self.status(project, code=2))
        later = self.outside(project, {"later.txt": "later\n"})
        self.assertNotEqual(self.run_as_printed(chain).returncode, 0)
        self.assertEqual((project.rev(), (project.root / "later.txt").read_text()), (later, "later\n"))

        project.git("reset", "--quiet", "--hard", "main")
        chain = self.commands(self.status(project, code=2))
        project.git("checkout", "--quiet", "-b", "other", was)
        other = project.commit({"theirs.txt": "kept\n"})
        self.assertEqual(self.run_as_printed(chain).returncode, 0)
        self.assertEqual((project.rev(), project.rev("other")), (was, other))
        self.assertEqual(((project.root / "theirs.txt").read_text(), project.git("status", "--porcelain")),
                         ("kept\n", ""))

    def test_private_files_that_moving_back_would_write_over_are_named_first(self):
        project = self.shop(files={"private.local": "shared\n", "folder/kept.local": "shared\n"})
        self.outside(project, {"private.local": None, "folder/kept.local": None, "new.txt": "n\n"})
        self.assertNotIn("move these aside", self.status(project, code=2))
        project.write("private.local", "PRIVATE\n")
        project.write("folder", "a file where a folder has to be\n")
        out = self.status(project, code=2)
        warning = out.split("move these aside")[1].split("git -C")[0]
        self.assertIn("private.local", warning)
        self.assertIn("folder", warning)
        self.assertNotIn("new.txt", warning)

    def test_main_checked_out_nowhere_is_moved_back_without_touching_any_files(self):
        project = self.shop()
        project.git("checkout", "--quiet", "-b", "elsewhere")
        was = project.rev()
        tree = project.git("rev-parse", "main^{tree}")
        outside = project.git("commit-tree", tree, "-p", was, "-m", "from somewhere")
        project.unguarded("update-ref", "refs/heads/main", outside)
        out = self.status(project, code=2)
        self.assertNotIn("read-tree", out)
        self.moved_back(project, out)
        self.assertEqual(project.rev(), was)

    def test_files_that_a_refused_merge_left_are_named_with_the_command_that_clears_them(self):
        project = self.shop()
        tip = project.work("banner", {"banner.txt": "sale\n"})
        main = project.rev()
        project.write("price.py", "MINE\n")
        self.assertNotEqual(project.git("merge", "--quiet", "banner", check=False).returncode, 0)
        out = self.status(project)
        self.assertIn("holds the files of banner", out)
        command = "git -C %s read-tree -m -u %s %s" % (shlex.quote(str(project.root)), tip, main)
        self.assertIn(command, out)
        self.assertEqual(self.run_as_printed(command).returncode, 0)
        self.assertFalse((project.root / "banner.txt").exists())
        self.assertEqual((project.root / "price.py").read_text(), "MINE\n")
        self.assertNotIn("holds the files of", self.status(project))

    def test_every_other_change_from_outside_can_be_undone_too(self):
        for name in ("rewound", "gone", "symbolic"):
            with self.subTest(name):
                project = self.shop()
                project.work("x", good("x"))
                self.merge(project, "x")
                was = project.rev()
                if name == "rewound":
                    project.unguarded("reset", "--quiet", "--hard", "HEAD~1")
                elif name == "gone":
                    project.unguarded("checkout", "--quiet", "--detach")
                    project.unguarded("update-ref", "-d", "refs/heads/main")
                else:
                    project.unguarded("branch", "elsewhere", "HEAD~1")
                    project.unguarded("symbolic-ref", "refs/heads/main", "refs/heads/elsewhere")
                out = self.status(project, code=2)
                self.assertIn("waiting to go in: nothing", out)
                self.assertNotIn("veto init", out)  # nothing is wrong with the hook
                self.moved_back(project, out)
                self.assertEqual(project.rev(), was)

    def test_an_open_door_is_named_and_the_rest_is_still_told(self):
        project = self.shop()
        project.state().hand_in("x", project.work("x", good("x")))
        hook = project.root / ".git/hooks/reference-transaction"
        script(hook, "exit 0\n")
        out = self.status(project, code=2)
        for text in ("door: the door is not locked", str(hook), "veto init --yes", "waiting to go in (1)",
                     "Lock the door before anything else"):
            self.assertIn(text, out)
        self.assertEqual(hook.read_text(), "#!/bin/sh\nexit 0\n")
        hook.unlink()
        project.git("config", "core.hooksPath", "/dev/null")
        self.assertIn("door: the door is not locked", self.status(project, code=2))

    def test_a_hook_that_had_to_be_put_back_is_mentioned(self):
        project = self.shop()
        hook = project.root / ".git/hooks/reference-transaction"
        for command in (["status"], ["merge"]):
            hook.unlink()
            done = project.veto(*command)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn("the hook at %s was missing" % hook, done.stderr)
        self.assertNotIn("was missing", self.status(project))

    def test_a_move_that_was_cut_off_before_it_was_recorded(self):
        project = self.shop()
        old, new = project.rev(), project.work("x", good("x"))
        project.state().hand_in("x", new)
        project.state().approve(old, new, branches=["x"], tested=True, owner=None, answer=None, outside=False)
        project.git("merge", "--quiet", "--ff-only", "x")
        out = self.status(project)
        self.assertIn("had not been written down; it is now", out)
        self.assertIn("last in: x,", out)
        self.assertIn("waiting to go in: nothing", out)

    def test_while_a_merge_is_running(self):
        gate = merge_helpers.Gate(self.folder)
        project = self.shop(setup=[gate.command])
        # A hooks folder of its own in every worktree: the temporary checkout has none, and is not one.
        project.git("config", "core.hooksPath", ".husky")
        project.write(".git/info/exclude", ".shared_agent/\n.husky/\n")
        project.veto("status")  # puts the hook in the new place
        project.work("a", good("a"))
        project.git("worktree", "remove", project.worktree("a"))
        process = self.start(project, "a")
        gate.reached()
        out = self.status(project)
        for text in ("A veto command is running right now", "door: locked", "waiting to go in (1):\n  a at ",
                     "Wait for the running command"):
            self.assertIn(text, out)
        self.assertNotIn("Run veto merge", out)
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "meanwhile")
        self.assertNotIn("outside the door", self.status(project))  # may be the running command's own move
        gate.open()
        self.end(process, code=2)

    def test_a_worktree_that_is_removed_while_it_is_tested(self):
        project = self.shop()
        gone = project.worktree("gone")

        def probe(repo, worktree):
            if worktree == gone:
                project.git("worktree", "remove", gone)
                raise FileNotFoundError(worktree)
            return True

        with mock.patch.object(install.door, "probe", probe):
            install.verify_door(project.repo(), project.state())

    def test_not_installed(self):
        project = self.project(door=False)
        self.assertIn("veto is not installed in this repository. Run: veto init", self.status(project, code=2))


if __name__ == "__main__":
    unittest.main()
