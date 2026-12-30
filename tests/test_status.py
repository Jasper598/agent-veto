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
from vetolib import install, osutil, safe_mode
from vetolib.status import snapshot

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
                     "nothing has come in since veto was installed", "version: v1 is open since ",
                     "waiting to go in: nothing", NOTHING_BACK, "veto look code v1"):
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


class Versions(Status):
    """Where the version stands, and the table of handbook 4.7 from the top, a row at a time."""

    def steps(self, project):
        return self.status(project).split("\nnext:\n")[1]

    def plan(self, project, version):
        project.write(".shared_agent/plans/%s.md" % version, "Add search.\n")

    def look(self, project, what, version, *parts):
        """What `veto look` records; a part is (the name of its answer file, its workspace or None)."""
        entries = []
        for name, workspace in parts:
            path = ".shared_agent/looks/%s/%s" % (version, name)
            entries.append({"feature": None, "branches": [], "agent": "codex", "model": "some-model",
                            "effort": "high", "task_file": path + ".task.md", "answer_file": path + ".md",
                            "dispatch": None, "workspace": None if workspace is None else str(workspace)})
        project.state().append("look", what=what, version=version, main=project.rev(), since=None, parts=entries)

    def answer(self, project, version, name):
        project.write(".shared_agent/looks/%s/%s.md" % (version, name), "Looks fine.\n")

    def listed_by_release(self, project, shown="Tests passed.", no_look=False):
        """What `veto release` records when it shows the list for main as it is now."""
        project.state().append("preview", version="v1", main=project.rev(), tested=True, tested_at=None,
                               no_look=no_look, shown=shown)

    def released(self, project):
        """What `veto release` records before it makes the tag."""
        project.state().append("release", version="v1", main=project.rev(), owner="yes", answer=None, no_look=True,
                               message="- base")

    def send_back(self, project, branch):
        """A branch of its own that was sent back and not fixed."""
        tip = project.work(branch, BROKEN)
        project.state().append("back", branch=branch, commit=tip, why="tests", detail=[], log=None)

    def test_row_1_what_is_unfinished_comes_before_the_version(self):
        project = self.shop()
        project.state().hand_in("x", project.work("x", good("x")))
        steps = self.steps(project)
        self.assertIn("Run veto merge", steps)
        self.assertNotIn("veto look code", steps)

    def test_row_1_with_no_version_open_what_waits_or_was_sent_back_needs_a_start_first(self):
        project = self.shop(version=None)
        project.state().hand_in("x", project.work("x", good("x")))
        steps = self.steps(project)
        self.assertIn("No version is open, so veto merge takes nothing in.", steps)
        self.assertIn("veto start <version> --item <n>", steps)
        self.assertLess(steps.index("veto start"), steps.index("veto merge: it tests"))
        self.assertNotIn("Run veto merge", steps)

        project.state().drop(project.state().waiting()[0])
        self.send_back(project, "bad")  # only a refusal is left
        self.plan(project, "v2")
        steps = self.steps(project)
        self.assertLess(steps.index("veto start v2 --item <n>"), steps.index("veto merge bad"))

    def test_row_2_a_release_without_its_tag(self):
        project = self.shop()
        self.released(project)
        steps = self.steps(project)
        self.assertIn("The release of v1 is on record, but its tag is not made yet. Run veto release v1", steps)
        self.assertNotIn("plan", steps)  # the next version comes after that
        # What was sent back and not fixed does not put the next start before it.
        self.send_back(project, "bad")
        steps = self.steps(project)
        self.assertLess(steps.index("veto release v1"), steps.index("veto start"))
        project.git("tag", "v1")
        self.assertNotIn("veto release", self.steps(project))

    def test_row_2_no_tag_is_offered_once_main_has_moved_past_the_release(self):
        project = self.shop()
        self.released(project)
        released = project.rev()
        project.work("hot", good("hot"))
        done = project.veto("allow", "hot", "--said", "let it in")  # needs no open version
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for left_over in (False, True):  # then also with a branch that was sent back, ahead of "veto start"
            if left_over:
                self.send_back(project, "bad")
            steps = self.steps(project)
            self.assertIn("its tag was never made and main has moved since, so veto release does not make it", steps)
            self.assertIn("git tag -a v1 %s" % released[:12], steps)
            self.assertIn("veto start v1 opens v1 again", steps)
            self.assertNotIn("Run veto release", steps)

    def test_row_3_the_list_for_main_as_it_is_now_is_shown_again(self):
        project = self.shop()
        # veto release --no-look: the owner waived the look, so none is asked for after the list either.
        self.listed_by_release(project, "Tests passed on main.\n\n- add search", no_look=True)
        steps = self.steps(project)
        self.assertIn("veto release v1 --item <n>", steps)
        self.assertIn("\n      Tests passed on main.\n\n      - add search\n", steps)
        self.assertNotIn("veto look code", steps)
        project.work("x", good("x"))
        self.merge(project, "x")  # main has moved: that list is out of date
        self.assertNotIn("Tests passed on main", self.status(project))

        # A look that was asked for after a list which needs one: veto release would refuse the answer.
        project = self.shop()
        self.look(project, "code", "v1", ("code-1", None))
        self.answer(project, "v1", "code-1")
        self.listed_by_release(project, "Tests passed on main.")
        self.assertIn("Tests passed on main.", self.steps(project))
        self.look(project, "code", "v1", ("code-2", None))
        steps = self.steps(project)
        self.assertIn("Wait for the look at the code of v1.", steps)
        self.assertNotIn("Tests passed on main.", steps)
        self.answer(project, "v1", "code-2")
        self.assertIn("Tests passed on main.", self.steps(project))

    def test_row_4_an_answer_that_is_not_there_yet_is_waited_for(self):
        project = self.shop()
        self.look(project, "code", "v1", ("code-1", None))
        out = self.status(project)
        self.assertIn("all of it: not answered yet", out)
        self.assertIn("Wait for the look at the code of v1.", out)
        self.assertIn("veto look code v1 --next", out)

        project = self.shop(version=None)
        self.plan(project, "v2")
        self.look(project, "plan", "v2", ("plan-1", None))
        out = self.status(project)
        self.assertIn("new plan v2: look number 1 is not answered yet, asked on ", out)
        self.assertIn("Wait for the look at the plan of v2.", out)
        self.assertIn("veto look plan v2 --next", out)

    def test_row_4_a_skipped_plan_look_is_not_waited_for_once_the_version_is_open(self):
        project = self.shop(version=None)
        self.plan(project, "v1")
        self.look(project, "plan", "v1", ("plan-1", None))
        project.state().append("start", version="v1", owner="go", answer=None, no_look=True)
        out = self.status(project)
        self.assertNotIn("Wait", out)
        self.assertNotIn("plan-1", out)
        self.assertIn("veto look code v1", out.split("\nnext:\n")[1])

    def test_row_5_with_nothing_open_and_no_new_plan_the_next_plan_is_written(self):
        project = self.shop(version=None)
        out = self.status(project)
        self.assertIn("version: none is open, and there is no new plan", out)
        self.assertIn("Write the plan of the next version: .shared_agent/plans/<version>.md", out)

    def test_row_6_a_new_plan_that_nobody_looked_at(self):
        project = self.shop(version=None)
        self.plan(project, "v2")
        out = self.status(project)
        self.assertIn("new plan v2: not looked at yet", out)
        self.assertIn("Run veto look plan v2.", out)
        self.assertIn("veto start v2 --no-look", out)

    def test_row_7_a_new_plan_that_was_looked_at(self):
        project = self.shop(version=None)
        self.plan(project, "v2")
        self.look(project, "plan", "v2", ("plan-1", None))
        self.answer(project, "v2", "plan-1")
        steps = self.steps(project)
        self.assertIn("(.shared_agent/looks/v2/plan-1.md)", steps)
        self.assertIn("veto start v2 --item <n>", steps)
        self.assertNotIn("veto look plan", steps)

    def test_row_8_an_open_version_whose_code_nobody_looked_at(self):
        steps = self.steps(self.shop())
        self.assertIn("veto merge <branch>", steps)
        self.assertIn("veto look code v1", steps)

    def test_row_9_the_look_is_answered_and_no_list_fits_main(self):
        project = self.shop()
        self.look(project, "code", "v1", ("code-1", None))
        self.answer(project, "v1", "code-1")
        out = self.status(project)
        self.assertIn("all of it: answered in .shared_agent/looks/v1/code-1.md", out)
        self.assertIn("After that: veto release v1", out)
        self.listed_by_release(project)
        project.work("x", good("x"))  # a change that the owner picked, let in after the list was made
        self.merge(project, "x")
        steps = self.steps(project)
        self.assertIn("After that: veto release v1", steps)
        self.assertNotIn("--item", steps)

    def test_workspaces_of_old_and_new_rounds_are_listed_but_not_one_that_is_still_at_work(self):
        project = self.shop()
        places = [self.folder / name for name in ("look a", "look b", "look b again")]
        for place in places:
            place.mkdir()
        a, b, again = places

        def to_remove():
            lines = self.status(project).splitlines()
            return [shlex.split(line)[4] for line in lines if line.startswith("  orca worktree rm --worktree ")]

        def wanted(*folders):
            return ["path:%s" % folder for folder in folders]

        self.look(project, "code", "v1", ("code-a-1", a), ("code-b-1", b))
        self.assertEqual(to_remove(), [])  # both still at work
        self.answer(project, "v1", "code-a-1")
        self.assertEqual(to_remove(), wanted(a))
        # veto look code v1 --next: the answered part stays, the other is asked again, elsewhere.
        self.look(project, "code", "v1", ("code-a-1", a), ("code-b-2", again))
        self.assertEqual(to_remove(), wanted(a, b))
        self.answer(project, "v1", "code-b-2")
        self.assertEqual(to_remove(), wanted(a, b, again))
        b.rmdir()
        self.assertEqual(to_remove(), wanted(a, again))
        safe_mode.enter(project.repo(), "merge", KeyError("x"))  # there, nothing is to be changed
        self.assertNotIn("orca worktree rm", self.status(project, code=2))


class TheSettings(Status):
    def test_settings_that_cannot_be_used_are_named_and_the_rest_is_still_told(self):
        project = self.shop()
        project.state().hand_in("x", project.work("x", good("x")))
        config = project.root / ".shared_agent/config.toml"
        good_text = config.read_text(encoding="utf-8")
        for text, said in ((good_text.replace('base = "main"', 'base = "other"'), 'base is "other"'),
                           ("test = [", "cannot be read")):
            config.write_text(text, encoding="utf-8")
            out = self.status(project, code=2)
            for part in ("door: locked", "settings: ", said, "waiting to go in (1)", "config.toml"):
                self.assertIn(part, out)


class TheSnapshot(Status):
    def same_next_steps(self, project, code=0):
        """snapshot(), which veto panel shows, gives the next steps that veto status prints."""
        found = snapshot(project.repo())
        done = project.veto("status")
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        self.assertEqual(found["errors"], [])
        self.assertEqual("".join("  - %s\n" % step for step in found["next_steps"]),
                         done.stdout.partition("\nnext:\n")[2])

    def test_it_says_what_to_do_next_as_status_does(self):
        project = self.shop()
        self.same_next_steps(project)
        project.work("broken", dict(BROKEN))
        self.merge(project, "broken", code=1)
        project.state().hand_in("later", project.work("later", good("later")))
        self.same_next_steps(project)
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "from somewhere")
        self.same_next_steps(project, code=2)
        safe_mode.enter(project.repo(), "merge", ValueError("it broke"))
        self.same_next_steps(project, code=2)


class ThePolicy(Status):
    """What [policy] leaves out, the next steps leave out too; a look that was asked for is still waited for."""

    steps, plan, look, answer = Versions.steps, Versions.plan, Versions.look, Versions.answer
    listed_by_release, same_next_steps = Versions.listed_by_release, TheSnapshot.same_next_steps

    def test_without_a_plan_look_the_owners_yes_to_the_plan_is_next(self):
        project = self.shop(version=None, policy={"require_plan_look": False})
        self.plan(project, "v2")
        self.assertIn("new plan v2: not looked at yet, which the project's policy does not require",
                      self.status(project))
        steps = self.steps(project)
        self.assertIn("Plan review is turned off in the project's policy: show the owner the plan of v2 "
                      "(.shared_agent/plans/v2.md) and get their yes, then veto start v2 --item <n>", steps)
        self.assertNotIn("veto look plan", steps)
        self.assertNotIn("--no-look", steps)
        self.same_next_steps(project)

        project.state().hand_in("x", project.work("x", good("x")))  # waits until a version is open
        steps = self.steps(project)
        self.assertIn("It needs .shared_agent/plans/v2.md; plan review is turned off in the project's policy, so no "
                      "look is needed.", steps)
        self.assertNotIn("veto look plan", steps)

        # A look that was asked for all the same is waited for, and its advice goes to the owner.
        project.state().drop(project.state().waiting()[0])
        self.look(project, "plan", "v2", ("plan-1", None))
        steps = self.steps(project)
        self.assertIn("Wait for the look at the plan of v2.", steps)
        self.assertNotIn("veto start v2", steps)
        self.answer(project, "v2", "plan-1")
        steps = self.steps(project)
        self.assertIn("(.shared_agent/looks/v2/plan-1.md)", steps)
        self.assertIn("veto start v2 --item <n>", steps)

    def test_without_a_code_look_the_release_is_next(self):
        project = self.shop(policy={"require_code_look": False})
        self.assertIn("its code has not been looked at yet, which the project's policy does not require",
                      self.status(project))
        steps = self.steps(project)
        self.assertIn("veto merge <branch>", steps)
        self.assertIn("veto release v1 (the project's policy does not require a look at the code)", steps)
        self.assertNotIn("veto look code", steps)
        self.same_next_steps(project)

        # The list of a release that needed no look is shown again, but not once a look is required.
        self.listed_by_release(project, "Tests passed on main.")
        self.assertIn("Tests passed on main.", self.steps(project))
        project.configure(test=[merge_helpers.CHECKS])
        self.assertNotIn("Tests passed on main.", self.steps(project))
        project.configure(test=[merge_helpers.CHECKS], policy={"require_code_look": False})

        self.look(project, "code", "v1", ("code-1", None))  # asked for all the same: it is waited for
        steps = self.steps(project)
        self.assertIn("Wait for the look at the code of v1.", steps)
        self.assertNotIn("Tests passed on main.", steps)

    def test_a_look_asked_for_after_a_list_without_one_is_waited_for(self):
        project = self.shop()
        self.listed_by_release(project, "Tests passed on main.", no_look=True)
        self.assertIn("Tests passed on main.", self.steps(project))
        self.look(project, "code", "v1", ("code-1", None))
        steps = self.steps(project)
        self.assertIn("Wait for the look at the code of v1.", steps)
        self.assertNotIn("Tests passed on main.", steps)


class WhatWasRun(Status):
    def test_the_last_change_that_came_in_says_how_it_was_tested(self):
        project = self.shop(fast_test=[merge_helpers.CHECKS], policy={"skip_tests_for_docs": True})

        def last_in(tier):
            self.assertEqual(snapshot(project.repo())["main"]["last_in"]["test_tier"], tier)
            return re.search(r"(?m)^  last in: .*? UTC, (.*)$", self.status(project))[1]

        project.work("x", good("x"))
        self.merge(project, "x")
        self.assertEqual(last_in("fast"), "fast-tested (full suite runs at release)")
        project.work("notes", {"notes.md": "about\n"})
        self.merge(project, "notes")
        self.assertEqual(last_in("docs"), "docs-only (tests skipped by policy; full suite runs at release)")
        project.work("hot", good("hot"))
        done = project.veto("allow", "hot", "--said", "let it in")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(last_in("none"), "untested")
        project.configure(test=[merge_helpers.CHECKS])  # no fast test any more: the full one is run
        project.work("y", good("y"))
        self.merge(project, "y")
        self.assertEqual(last_in("full"), "tested")


class TheLeadAndTheRules(Status):
    def test_they_are_told_to_whoever_takes_over(self):
        out = self.status(self.shop())
        self.assertNotIn("\nlead:", out)
        self.assertNotIn("rules of the project", out)

        project = self.shop(
            lead={"agent": "claude", "model": "some-model", "effort": "high", "name": "总负责人",
                  "role_prompt": "汇报用大白话。\n先给主人看计划。"},
            rules=[{"text": "给主人汇报一律用大白话短句"}, {"text": "Add no dependency.\nAsk first.", "scope": "writers"},
                   {"text": "switched off", "enabled": False}])
        out = self.status(project)
        self.assertIn("\nlead: 总负责人 (claude, some-model, high)\n  汇报用大白话。\n  先给主人看计划。\n", out)
        self.assertIn("\n  - [all] 给主人汇报一律用大白话短句\n  - [writers] Add no dependency.\n    Ask first.\n", out)
        self.assertNotIn("switched off", out)
        shown = snapshot(project.repo())["config"]
        self.assertEqual((shown["lead"]["name"], [rule["enabled"] for rule in shown["rules"]],
                          shown["policy"]["require_plan_look"]), ("总负责人", [True, True, False], True))


class TheDoor(Status):
    def commands(self, out):
        """The chain of commands that status prints for the owner, as one piece of text."""
        found = re.search(r"(?m)^      git .*(?:(?<=\\)\n      .*)*", out)
        self.assertTrue(found, out)
        return found[0]

    def run_as_printed(self, command):
        """From a folder that has nothing to do with the project."""
        return subprocess.run(command, shell=True, cwd=self.folder, encoding="utf-8", errors="replace",
                              capture_output=True)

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
        self.assertEqual((project.root / "price.py").read_text(encoding="utf-8"), "MINE\n")
        self.assertEqual(project.git("diff", "--cached", "--name-only"), "mine.txt")
        self.assertEqual((project.root / "old.txt").read_text(encoding="utf-8"), "old\n")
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
        self.assertEqual((project.rev(), (project.root / "new.txt").read_text(encoding="utf-8")),
                         (outside, "the owner's\n"))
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
        self.assertEqual((project.rev(), (project.root / "later.txt").read_text(encoding="utf-8")), (later, "later\n"))

        project.git("reset", "--quiet", "--hard", "main")
        chain = self.commands(self.status(project, code=2))
        project.git("checkout", "--quiet", "-b", "other", was)
        other = project.commit({"theirs.txt": "kept\n"})
        done = self.run_as_printed(chain)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((project.rev(), project.rev("other")), (was, other))
        theirs = (project.root / "theirs.txt").read_text(encoding="utf-8")
        self.assertEqual((theirs, project.git("status", "--porcelain")), ("kept\n", ""))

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
        command = "git -C %s read-tree -m -u %s %s" % (osutil.quote(str(project.root)), tip, main)
        self.assertIn(command, out)
        self.assertEqual(self.run_as_printed(command).returncode, 0)
        self.assertFalse((project.root / "banner.txt").exists())
        self.assertEqual((project.root / "price.py").read_text(encoding="utf-8"), "MINE\n")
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
        self.assertEqual(hook.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")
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
        gate = merge_helpers.Gate(self)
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
