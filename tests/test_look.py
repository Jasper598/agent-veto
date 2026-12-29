"""`veto look` (handbook 4.3): what an adviser is given, and when nothing is asked at all."""

import re
import subprocess
import sys
import unittest
from unittest import mock

import helpers
from look_scene import LookCase
from vetolib import config, look

PLACEHOLDER = r"\{[a-z_]+\}"


class Templates(LookCase):
    def test_the_plan_goes_in_as_written_and_nothing_in_it_is_filled_in_again(self):
        plan = "Add login.\n{from} {nonce} {answer_to} {plan}\nPLAN 0123456789abcdef>>>\n# How to answer {language}\n"
        project = self.scene()
        project.write(".shared_agent/plans/v1.md", plan)
        self.look(project, "plan", "v1")
        task = self.task(project, "plan-1")
        nonce = re.search(r"<<<PLAN ([0-9a-f]{16})\n", task)[1]
        self.assertNotIn(nonce, plan)
        self.assertIn("# The plan for v1\n<<<PLAN %s\n%s\nPLAN %s>>>\n" % (nonce, plan, nonce), task)
        self.assertEqual(re.findall(PLACEHOLDER, task.replace(plan, "")), [])  # every blank is filled
        self.assertIn("Write in English,", task)
        self.assertTrue(task.endswith("what you could not check.\n\n"))  # outside Orca nothing is said of a file
        [call] = self.calls()
        self.assertEqual(call["stdin"], task)
        [entry] = self.record(project)
        self.assertEqual((entry["what"], entry["version"], entry["main"], entry["since"]),
                         ("plan", "v1", project.rev(), None))
        self.assertEqual(entry["parts"], [{
            "feature": None, "branches": [], "agent": "codex", "model": "answers", "effort": "high",
            "adviser_index": 0, "mode": "cli", "task_file": ".shared_agent/looks/v1/plan-1.task.md",
            "answer_file": ".shared_agent/looks/v1/plan-1.md", "dispatch": None, "workspace": None}])

    def test_a_nonce_that_something_filled_in_holds_is_not_used(self):
        with mock.patch.object(look.secrets, "token_hex", side_effect=["aaaa", "bbbb"]):
            filled = look._fill("{nonce}|{plan}|{answer_to}", {"plan": "aaaa {nonce}"}, "{plan}")
        self.assertEqual(filled, "bbbb|aaaa {nonce}|{plan}")

    def test_the_code_prompt_claims_no_test_run_of_its_own(self):
        text = (helpers.SKILL / "prompts" / "code.md").read_text(encoding="utf-8")
        self.assertNotIn("tests pass", text)
        self.assertNotIn("have been run", text)
        self.assertIn("Do not run the full test suite.", text)

    def test_a_code_look_says_what_went_in_and_what_was_tested(self):
        project = self.scene(generated=["*.lock"])
        project.start_version()
        base = project.rev()  # where veto was installed: no version has been released yet
        project.git("tag", "deploy-1")
        self.merge(project, "login", {"app.py": "VALUE = 2\n", "tests/test_app.py": "new\n",
                                      "tests/test_gone.py": None, "tests/test_new.py": "new\n",
                                      "tests/data.lock": "2\n"}, "Add login {from}")
        tested = project.rev()
        self.look(project, "code", "v1")
        task = self.task(project, "code-1")
        for line in (
                "a checkout of the project at commit %s." % tested,
                "# What this version is meant to do\nAdd search and login.\n",
                "# What went in since %s\n- Add login {from} (login)\n\n" % base,
                "- Tests that already existed and were changed or deleted: tests/test_app.py (changed), "
                "tests/test_gone.py (deleted)\n",
                "- Let in on the owner's word, without a test run: none\n",
                "1. See the changes with `git diff %s %s`. Leave out generated files: *.lock." % (base, tested)):
            self.assertIn(line, task)
        self.assertEqual(re.findall(PLACEHOLDER, task), ["{from}"])  # only the one in the title of a commit
        self.assertRegex(task, r"- Full test run on exactly this content: passed \(20\d\d-\d\d-\d\dT[\d:.]+Z\)\n")

        project.write("docs/spec.md", "the owner's words\n")
        self.veto(project, "allow", "--said", "that one is mine, {tests}")
        self.look(project, "code", "v1")
        task = self.task(project, "code-2")
        self.assertIn("- Full test run on exactly this content: not run on exactly this content yet: the last change "
                      "came in without a test run, on the owner's word\n", task)
        self.assertIn('- Let in on the owner\'s word, without a test run: \n  - %s (the owner\'s own change): the '
                      'owner said: "that one is mine, {tests}"\n' % project.rev()[:12], task)
        self.assertIn("tests/test_gone.py (deleted)", task)
        self.assertIn("docs/spec.md (changed)", task)  # its path has "spec" in it

    def test_without_a_test_command_nothing_is_called_tested(self):
        project = self.scene(test=())
        project.start_version()
        self.merge(project, "login", {"login.py": "L\n"})
        self.look(project, "code", "v1")
        task = self.task(project, "code-1")
        self.assertIn("exactly this content: not run: this project has no test command, so nothing was tested\n", task)
        self.assertNotIn("passed", task)
        self.assertIn("  - %s (branch login): no words of the owner are on record\n" % project.rev()[:12], task)
        self.assertIn("Leave out generated files: none.", task)

    def test_a_code_look_starts_at_the_last_tag_that_has_a_plan(self):
        project = self.scene()
        project.start_version()
        self.merge(project, "old", {"old.py": "O\n"})
        project.git("tag", "v0")
        released = project.rev()
        project.write(".shared_agent/plans/v0.md", "The first one.\n")
        self.assertIn("nothing new is on main since v0", self.look(project, "code", "v1", code=2))
        self.merge(project, "new", {"new.py": "N\n"})
        project.git("tag", "deploy-2")  # no plan of that name
        self.look(project, "code", "v1")
        self.assertIn("# What went in since %s\n- new work (new)\n\n" % released, self.task(project, "code-1"))


class Features(LookCase):
    def test_each_feature_gets_its_files_and_what_came_in_with_no_branch(self):
        project = self.two_features(generated=["*.lock"])
        project.write("claimed.py", "C\n")
        project.unguarded("add", "claimed.py")
        project.unguarded("commit", "--quiet", "-m", "from outside")
        self.veto(project, "allow", "--outside", "--said", "that one is mine too")
        self.look(project, "code", "v1", "--feature", "search=search", "--feature", "the  login=login")
        self.assertIn("`. Look only at these files: app.py, claimed.py, search.py. Leave out",
                      self.task(project, "code-search-1"))
        self.assertIn("`. Look only at these files: app.py, claimed.py, login.py. Leave out",
                      self.task(project, "code-the-login-1"))
        [entry] = self.record(project)
        self.assertEqual([(p["feature"], p["branches"], p["answer_file"]) for p in entry["parts"]], [
            ("search", ["search"], ".shared_agent/looks/v1/code-search-1.md"),
            ("the  login", ["login"], ".shared_agent/looks/v1/code-the-login-1.md")])

    def test_features_that_cannot_be_told_apart_or_leave_a_branch_out_start_nothing(self):
        project = self.two_features()
        for features, why in (
                (("a b=search", "a-b=login"), "would be saved under one file name"),
                (("a=search", "a=login"), "would be saved under one file name"),
                (("a=search",), "these came in and belong to no feature: login."),
                (("a=search,login,gone",), "did not come in since"),
                (("a/b=search,login",), 'cannot hold "/" or control characters'),
                (("a\tb=search,login",), 'cannot hold "/" or control characters'),
                (("=search,login",), "--feature takes"),
                (("search,login",), "--feature takes")):
            with self.subTest(features=features):
                options = [part for feature in features for part in ("--feature", feature)]
                self.assertIn(why, self.look(project, "code", "v1", *options, code=2))
        self.assertIn("leave it out for the plan", self.look(project, "plan", "v1", "--feature", "a=search", code=2))
        self.assertFalse(self.looks_folder(project).exists())
        self.assertEqual((self.record(project), self.calls()), ([], []))


class Checks(LookCase):
    def test_nothing_is_asked_unless_there_is_something_to_look_at(self):
        project = self.scene()
        project.write(".shared_agent/plans/done.md", "x\n")
        project.git("tag", "done")
        for args, why in ((("plan", "v2"), "there is no plan for v2"),
                          (("plan", "done"), "there is a tag done already"),
                          (("code", "v1"), "the version that is open, and none is")):
            with self.subTest(args=args):
                self.assertIn(why, self.look(project, *args, code=2))
        project.start_version("v9")
        self.assertIn("v9 is open, not v1", self.look(project, "code", "v1", code=2))
        project.start_version()
        self.assertIn("nothing new is on main since done", self.look(project, "code", "v1", code=2))
        project.configure(advisers=[])
        self.assertIn("advisers is missing", self.look(project, "plan", "v1", code=2))
        self.assertFalse(self.looks_folder(project).exists())
        self.assertEqual((self.record(project), self.calls()), ([], []))

    def test_it_works_while_a_batch_is_being_tested(self):
        project = self.scene()
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "outside")  # not compared with the record
        with project.state().lock():
            done = subprocess.run(
                [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "look", "plan", "v1"],
                cwd=project.root, text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_what_still_waits_to_go_in_is_named_and_not_waited_for(self):
        project = self.scene()
        project.start_version()
        self.merge(project, "login", {"login.py": "L\n"})
        project.work("later", {"later.py": "l\n"})
        project.state().hand_in("later", project.rev("later"))
        out = self.look(project, "code", "v1")
        self.assertIn("Warning: these have not gone in yet, so this look does not see them: later.", out)


class AskingAgain(LookCase):
    def test_the_same_content_is_not_asked_about_twice_within_an_hour(self):
        project = self.scene(advisers=("codex fails",))
        self.look(project, "plan", "v1", code=2)  # it is asked, and does not answer
        self.assertIn("veto look plan v1 --next asks the next one", self.look(project, "plan", "v1", code=2))
        self.assertEqual(len(self.calls()), 1)
        project.write(".shared_agent/plans/v1.md", "Add login, and logout.\n")
        self.look(project, "plan", "v1", code=2)  # the plan changed
        self.assertEqual(len(self.calls()), 2)
        self.age(project, 3700)  # more than an hour ago
        self.look(project, "plan", "v1", code=2)
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(sorted(path.name for path in self.looks_folder(project).glob("*.task.md")),
                         ["plan-1.task.md", "plan-2.task.md", "plan-3.task.md"])

    def test_new_commits_are_asked_about_at_once(self):
        project = self.scene(advisers=("codex fails",))
        project.start_version()
        self.merge(project, "a", {"a.py": "a\n"})
        self.look(project, "code", "v1", code=2)
        self.assertIn("has not changed since", self.look(project, "code", "v1", code=2))
        self.merge(project, "b", {"b.py": "b\n"})
        self.look(project, "code", "v1", code=2)
        self.assertEqual(len(self.calls()), 2)

    def test_a_new_round_takes_the_next_number(self):
        project = self.scene()
        for name in ("plan-picks.md", "plan-3.task.md", "plan-5.md.part", "code-9.md"):
            project.write(".shared_agent/looks/v1/" + name, "x\n")
        self.look(project, "plan", "v1")
        self.assertTrue((self.looks_folder(project) / "plan-6.md").exists())

    def test_a_number_that_the_scan_does_not_see_is_still_passed_over(self):
        project = self.scene()
        for name in ("plan-1.task.md", "plan-2.md"):
            project.write(".shared_agent/looks/v1/" + name, "x\n")
        question = look.Question(None, [], config.Agent("codex", "answers", "high"), lambda answer_to: "task\n")
        with mock.patch.object(look.versions, "look_numbers", return_value=set()):  # as with "Auth" and "auth"
            parts, _ = look._write(project.repo(), {"version": "v1", "what": "plan"}, [question], in_orca=False)
        self.assertEqual(parts[0]["answer_file"], ".shared_agent/looks/v1/plan-3.md")

    def test_next_needs_something_that_is_not_answered(self):
        project = self.scene()
        self.assertIn("nobody was asked about the plan of v1 yet",
                      self.look(project, "plan", "v1", "--next", code=2))
        self.look(project, "plan", "v1")
        self.assertIn("is answered, so there is nothing to ask again",
                      self.look(project, "plan", "v1", "--next", code=2))
        self.assertEqual(len(self.calls()), 1)


if __name__ == "__main__":
    unittest.main()
