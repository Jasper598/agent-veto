"""`veto release` (handbook 4.4): the list for the owner, and the tag on the owner's word."""

import signal
import subprocess
import sys
import unittest
from datetime import datetime

import helpers
from merge_helpers import BROKEN, WAIT, Pipe, ShopCase, backs, good
from stand_ins import FakeOrca, asked, said


def section(output, title):
    """The lines of the part of the list that begins with `title`, without their indent."""
    lines = output.split("\n")
    first = next(number for number, line in enumerate(lines) if line.startswith(title))
    found = []
    for line in lines[first + 1:]:
        if not line.startswith("  "):
            break
        found.append(line.strip())
    return found


class Releasing(ShopCase):
    def setUp(self):
        super().setUp()
        self.orca = FakeOrca(self)

    def release(self, project, *args, code=0, version="v1"):
        done = project.veto("release", version, *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def refused(self, project, why, *args, version="v1"):
        out = self.release(project, *args, code=2, version=version)
        self.assertIn(why, out)
        self.assertEqual(self.recorded(project, "release"), [])
        return out

    def recorded(self, project, kind):
        return [entry for entry in project.state().entries() if entry["kind"] == kind]

    def allow(self, project, branch, files=None):
        """The owner lets `branch` in without a test run."""
        project.work(branch, files or good(branch))
        done = project.veto("allow", branch, "--said", "let %s in" % branch)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def looked(self, project, answered=True):
        """A look at the code of v1, asked about the commit that main is at now."""
        name = ".shared_agent/looks/v1/code-1"
        project.write(name + ".task.md", "what to look at\n")
        if answered:
            project.write(name + ".md", "Looks fine.\n")
        part = {"feature": None, "branches": [], "agent": "claude", "model": "some-model", "effort": "high",
                "task_file": name + ".task.md", "answer_file": name + ".md", "dispatch": None, "workspace": None}
        project.state().append("look", what="code", version="v1", main=project.rev(), since=None, parts=[part])

    def answer(self, project, words="Release it", event="e2", after=60):
        """The owner's answer on item 7, given `after` seconds after the last list was written down."""
        at = datetime.fromisoformat(self.recorded(project, "preview")[-1]["at"]).timestamp() + after
        self.orca.events(asked("Release v1?"), said(words, event=event, at=int(at * 1000)))

    def read_by_orca(self):
        return (self.orca.folder / "asked").exists()

    def tag_lines(self, project):
        return project.git("for-each-ref", "--format=%(contents)", "refs/tags/v1").split("\n")

    # --- the list

    def test_a_tested_main_is_not_tested_again_and_what_was_let_in_is_tested_once(self):
        project = self.shop()
        project.work("login", good("login"))
        self.merge(project, "login")
        self.looked(project)
        [landed] = self.recorded(project, "in")
        out = self.release(project)
        self.assertEqual(self.runs(), 1)  # the run of veto merge and no other
        self.assertIn("Tests: passed on %s %s UTC." % (landed["at"][:10], landed["at"][11:16]), out)
        self.assertEqual(section(out, "Came in after the code look"), ["none"])
        self.assertEqual(section(out, "Came in without a test run"), ["none"])
        self.assertEqual(section(out, "Sent back and not fixed"), ["none"])
        self.assertIn("veto release v1 --item <n>", out)
        [first] = self.recorded(project, "preview")
        self.assertEqual((first["main"], first["tested"], first["tested_at"], first["no_look"]),
                         (project.rev(), True, landed["at"], False))
        self.assertIn(first["shown"], out)

        self.allow(project, "hot")
        out = self.release(project)
        self.assertEqual(self.runs(), 2)  # this commit has not been tested yet
        self.assertEqual(section(out, "Came in after the code look"), ["%s hot work (hot)" % project.rev()[:12]])
        [untested] = section(out, "Came in without a test run since veto was installed")
        self.assertIn('hot: the owner said "let hot in"', untested)
        second = self.recorded(project, "preview")[-1]
        self.assertEqual((second["main"], second["tested"]), (project.rev(), True))

        self.assertIn(second["shown"], self.release(project))
        self.assertEqual(self.runs(), 2)
        self.assertEqual(self.recorded(project, "preview"), [first, second])  # not written down again

    def test_without_a_test_command_the_list_says_so_and_nothing_is_run(self):
        project = self.shop(test=())
        out = self.release(project, "--no-look")
        self.assertIn("Tests: NOT tested, because no test command is configured.", out)
        self.assertIn("Code look: NOBODY has looked at this code.", out)
        [shown] = self.recorded(project, "preview")
        self.assertEqual((shown["tested"], shown["tested_at"], shown["no_look"]), (False, None, True))
        self.assertEqual(self.runs(), 0)
        self.release(project, "--said", "ship it")  # listed with --no-look: not needed again
        [released] = self.recorded(project, "release")
        self.assertEqual((released["no_look"], released["message"]), (True, "v1"))  # nothing came in
        self.assertEqual(self.tag_lines(project), ["v1"])

    def test_each_way_in_without_a_test_run_is_listed_with_who_let_it_in(self):
        project = self.shop(test=())
        project.work("login", good("login"))
        self.merge(project, "login")
        project.write("price.py", "def discount(rate):\n    return 100 - rate\n")
        self.assertEqual(project.veto("allow", "--said", "mine, as it is").returncode, 0)
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "by hand")
        self.assertEqual(project.veto("allow", "--outside", "--said", "those too").returncode, 0)
        merged, own, claimed = section(self.release(project, "--no-look"), "Came in without a test run")
        self.assertIn("login: let in by veto merge without a test command", merged)
        self.assertIn('the owner\'s own change: the owner said "mine, as it is"', own)
        self.assertIn('commits from outside the door that the owner claimed: the owner said "those too"', claimed)

    def test_what_was_sent_back_and_not_fixed_is_listed(self):
        project = self.shop()
        project.work("bad", BROKEN)
        project.work("gone", {"check_gone.py": "assert False\n"})
        project.write("notes.txt", "not committed\n", cwd=project.worktree("dirty"))
        for branch in ("bad", "gone", "dirty"):
            project.veto("merge", branch)
        self.assertEqual(backs(project), [("bad", "tests"), ("gone", "tests"), ("dirty", "uncommitted")])
        project.git("worktree", "remove", "--force", project.worktree("gone"))
        project.git("branch", "--quiet", "-D", "gone")
        out = self.release(project, "--no-look")
        bad, dirty = section(out, "Sent back and not fixed")
        first = project.rev("bad")[:12]
        self.assertIn("bad at %s: tests failed" % first, bad)
        self.assertIn("dirty at %s: uncommitted files" % project.rev("dirty")[:12], dirty)
        self.assertNotIn("gone", out)  # a deleted branch is withdrawn

        project.commit({"check_broken.py": None}, "mend it", cwd=project.worktree("bad"))
        (project.worktree("dirty") / "notes.txt").unlink()
        runs = self.runs()
        [bad] = section(self.release(project, "--no-look"), "Sent back and not fixed")
        # main did not move, so a new list takes over the result of the last one.
        before, after = self.recorded(project, "preview")
        self.assertEqual((self.runs(), after["tested_at"]), (runs, before["tested_at"]))
        self.assertIn("bad at %s: tests failed" % first, bad)
        self.assertIn("the branch is at %s now and has not been handed in again" % project.rev("bad")[:12], bad)
        self.merge(project, "bad")
        self.assertEqual(section(self.release(project, "--no-look"), "Sent back and not fixed"), ["none"])

    def test_a_main_that_fails_its_tests_is_not_listed(self):
        project = self.shop()
        noisy = "for n in range(1, 41): print('noise %02d.' % n)\nassert False\n"
        self.allow(project, "noisy", {"check_noisy.py": noisy})
        for args in (("--no-look",), ("--no-look", "--said", "go")):
            out = self.refused(project, "the tests fail on main", *args)
            self.assertIn("noise 40.", out)
            self.assertNotIn("noise 05.", out)  # the last 30 lines, not the whole log
            self.assertIn("Test output: %s" % (project.root / ".shared_agent" / "logs"), out)
        self.assertEqual(self.recorded(project, "preview"), [])
        self.assert_clean(project)

    def test_a_stop_while_it_tests_leaves_no_list(self):
        pipe = Pipe(self)
        project = self.shop(test=(pipe.hang(),))
        process = subprocess.Popen(
            [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "release", "v1", "--no-look"],
            cwd=project.root, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, **helpers.to_be_stopped())
        self.addCleanup(process.kill)
        pipe.started()
        helpers.interrupt(process, signal.SIGTERM)
        out, err = process.communicate(timeout=WAIT)
        self.assertEqual(process.returncode, 2, out + err)
        self.assertIn("stopped before it was done", err)
        pipe.gone()
        self.assertEqual(self.recorded(project, "preview"), [])
        self.assert_clean(project)

    # --- what stops it

    def test_what_is_missing_stops_it_before_any_answer_is_read(self):
        project = self.shop(version=None)
        ways = ((), ("--item", "7"))
        for args in ways:
            self.refused(project, "no version is open", *args)
        project.start_version("v1")
        for args in ways:
            self.refused(project, "v2 is not the open version, v1 is", *args, version="v2")
        project.work("login", good("login"))
        project.state().hand_in("login", project.rev("login"))
        for args in ways:
            self.refused(project, "these still wait to go into main: login", *args)
        self.merge(project, "login")
        for args in ways:
            self.refused(project, "nobody has looked at the code of v1", *args)
        self.looked(project, answered=False)
        for args in ways:
            out = self.refused(project, "is not answered yet", *args)
            self.assertIn(".shared_agent/looks/v1/code-1.md", out)
        self.assertEqual(self.recorded(project, "preview"), [])
        self.assertFalse(self.read_by_orca())
        # A queue file of what is in main already holds nothing up.
        project.state().hand_in("login", project.rev("login"))
        self.assertIn("Code look: the latest one is not answered", self.release(project, "--no-look"))

    def test_an_answer_from_before_the_list_or_one_used_already_does_not_do(self):
        project = self.shop(version=None)
        project.state().append("start", version="v1", owner="go", answer="7:e2", no_look=True)
        self.release(project, "--no-look")
        self.answer(project, event="e2")  # the answer that started it
        self.refused(project, "the answer 7:e2 was already used", "--item", "7")
        self.answer(project, event="e3", after=-60)
        self.refused(project, "the answer 7:e3 is older than the release preview for v1", "--item", "7")
        self.answer(project, event="e4")
        self.release(project, "--item", "7")

    def test_a_tag_that_is_there_already_is_neither_moved_nor_taken_over(self):
        project = self.shop()
        self.release(project, "--no-look")
        project.git("tag", "v1")  # by hand
        for args in (("--no-look",), ("--no-look", "--said", "go")):
            self.refused(project, "there is a tag v1 already, at %s" % project.rev()[:12], *args)
        self.assertEqual(project.git("cat-file", "-t", "refs/tags/v1"), "commit")  # left as it was

        project.git("tag", "-d", "v1")
        older = project.rev()
        self.allow(project, "hot")
        project.git("tag", "-a", "v1", "-m", "by hand", older)
        self.refused(project, "there is a tag v1 already, at %s" % older[:12], "--no-look", "--said", "go")
        # Also when the release is on record and only its tag would be left to make.
        project.state().append("release", version="v1", main=project.rev(), owner="go", answer=None,
                               no_look=True, message="v1")
        self.assertIn("the record says v1 is released at %s" % project.rev()[:12], self.release(project, code=2))
        self.assertEqual(project.rev("refs/tags/v1"), older)

    # --- on the owner's word

    def test_the_owners_yes_to_the_list_tags_the_version_and_closes_it(self):
        project = self.shop()
        project.work("login", good("login"), message="#12 log people in")
        self.merge(project, "login")
        project.work("cart", good("cart"))
        self.merge(project, "cart")
        self.looked(project)
        self.release(project)
        self.answer(project, "Yes, release it")
        out = self.release(project, "--item", "7")
        self.assertIn("The owner's words: Yes, release it", out)
        self.assertIn("v1 is released: the tag v1 is at %s" % project.rev()[:12], out)
        self.assertEqual(project.git("cat-file", "-t", "refs/tags/v1"), "tag")  # annotated
        self.assertEqual(project.rev("refs/tags/v1"), project.rev())
        self.assertEqual(self.tag_lines(project), ["#12 log people in", "cart work"])  # no branch names
        [entry] = self.recorded(project, "release")
        self.assertEqual([entry[name] for name in ("version", "main", "owner", "answer", "no_look", "message")],
                         ["v1", project.rev(), "Yes, release it", "7:e2", False, "#12 log people in\ncart work"])
        self.assertIn("v1 is tagged at %s already" % project.rev()[:12], self.release(project))
        self.assertIn("no version is open", self.merge(project, "cart", code=2).stderr)
        self.allow(project, "hot")
        self.assertIn("v1 is released already", self.release(project, code=2))

    def test_a_main_that_moved_is_listed_anew_and_the_answer_is_not_used(self):
        project = self.shop()
        self.looked(project)
        self.release(project)
        self.answer(project)
        self.allow(project, "hot")
        out = self.release(project, "--item", "7", code=2)
        self.assertIn("main has moved since the list was shown", out)
        self.assertIn('hot: the owner said "let hot in"', out)  # the new list is printed
        self.assertEqual(self.recorded(project, "release"), [])
        self.assertFalse(self.read_by_orca())
        self.assertEqual(self.recorded(project, "preview")[-1]["main"], project.rev())
        self.answer(project, "Still yes", event="e3")
        self.release(project, "--item", "7")
        self.assertEqual(self.recorded(project, "release")[0]["owner"], "Still yes")

    def test_no_look_said_for_a_list_does_not_hold_once_main_has_moved(self):
        project = self.shop()
        self.release(project, "--no-look")
        self.allow(project, "hot")
        self.refused(project, "nobody has looked at the code of v1", "--said", "go")
        self.assertEqual(len(self.recorded(project, "preview")), 1)

    def test_a_version_begun_again_is_listed_anew(self):
        project = self.shop()
        self.release(project, "--no-look")
        project.start_version("v1")
        # Nothing of the list from before counts, not its --no-look either.
        self.refused(project, "nobody has looked at the code of v1", "--said", "go")
        out = self.release(project, "--no-look", "--said", "go", code=2)
        self.assertIn("no list has been shown for v1 since it was started", out)
        self.assertEqual(self.recorded(project, "release"), [])
        self.assertEqual(len(self.recorded(project, "preview")), 2)
        self.assertEqual(self.runs(), 1)  # the commit was tested for the first list
        self.release(project, "--said", "go")

    def test_a_tag_that_could_not_be_signed_is_made_later_without_asking_again(self):
        project = self.shop()
        project.work("login", good("login"))
        self.merge(project, "login")
        self.release(project, "--no-look")
        project.git("config", "tag.gpgSign", "true")
        project.git("config", "gpg.program", "false")
        out = self.release(project, "--said", "release it", code=2)
        self.assertIn("gpg failed to sign", out)
        self.assertIn("no new answer is needed", out)
        [entry] = self.recorded(project, "release")  # written down before the tag
        self.assertEqual(entry["message"], "login work")
        self.assertEqual(project.git("tag"), "")
        self.assertIn("gpg failed to sign", self.release(project, code=2))  # still broken
        project.git("config", "--unset", "tag.gpgSign")
        self.assertIn("v1 is released", self.release(project))
        self.assertEqual(project.git("cat-file", "-t", "refs/tags/v1"), "tag")
        self.assertEqual(self.tag_lines(project), ["login work"])
        self.assertEqual(project.rev("refs/tags/v1"), entry["main"])
        self.assertEqual(self.recorded(project, "release"), [entry])
        self.assertIn("v1 is tagged at %s already" % entry["main"][:12],
                      self.release(project, "--said", "release it again"))

    def test_a_release_whose_tag_is_missing_is_not_made_once_main_has_moved(self):
        project = self.shop()
        self.release(project, "--no-look")
        # As a cut between the record and the tag leaves it.
        project.state().append("release", version="v1", main=project.rev(), owner="go", answer=None,
                               no_look=True, message="v1")
        self.allow(project, "hot")  # veto allow needs no open version
        self.assertIn("its tag was never made, and main has moved since", self.release(project, code=2))
        self.assertEqual(project.git("tag"), "")
        project.start_version("v1")  # begun again, it is released anew
        self.release(project, "--no-look")
        self.release(project, "--said", "go")
        self.assertEqual(project.rev("refs/tags/v1"), project.rev())


if __name__ == "__main__":
    unittest.main()
