"""`veto start` (handbook 4.4): what it takes to open a version."""

import subprocess
import sys
import unittest

import helpers
from merge_helpers import answers, good
from stand_ins import FakeOrca, asked, said
from vetolib import versions


class Starting(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.orca = FakeOrca(self)
        self.project_ = self.project()
        self.project_.configure()

    def write(self, path, content):
        return self.project_.write(".shared_agent/" + path, content)

    def planned(self, version="v1", look=True):
        """A plan for `version`, and with `look` an answered look at it, whose file is returned."""
        self.write("plans/%s.md" % version, "Add login.\n")
        return self.write("looks/%s/plan-1.md" % version, "Looks fine.\n") if look else None

    def yes(self, when):
        """The owner's answer on item 7, given at `when` (seconds since 1970)."""
        self.orca.events(asked("Start it?"), said("Go ahead", at=int(when * 1000)))

    def start(self, *args, code=0):
        done = self.project_.veto("start", *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def started(self):
        return [entry for entry in self.project_.state().entries() if entry["kind"] == "start"]

    def test_the_owners_yes_starts_the_version_and_veto_merge_takes_work(self):
        self.yes(self.planned().stat().st_mtime + 60)
        self.project_.work("login", good("login"))
        self.assertEqual(self.project_.veto("merge", "login").returncode, 2)  # no version is open yet
        out = self.start("v1", "--item", "7")
        self.assertIn("The owner's words: Go ahead", out)
        self.assertIn("v1 has started", out)
        self.assertNotIn("replaces", out)
        [entry] = self.started()
        self.assertEqual([entry[name] for name in ("version", "owner", "answer", "no_look")],
                         ["v1", "Go ahead", "7:e2", False])
        done = self.project_.veto("merge", "login")
        self.assertEqual(answers(done.stdout), {"login": "in, not tested"}, done.stderr)

    def test_without_a_look_when_the_owner_says_so(self):
        self.planned(look=False)
        self.start("v1", "--no-look", "--said", "start, no look needed")
        [entry] = self.started()
        self.assertEqual((entry["no_look"], entry["owner"], entry["answer"]), (True, "start, no look needed", None))

    def test_a_plan_is_needed_and_a_released_version_does_not_start_again(self):
        self.write("plans/empty.md", "\n \n")
        self.write("plans/done.md", "x\n")
        self.project_.git("tag", "done")
        for version, why in (("v1", "there is no plan for v1"), ("empty", "is empty"),
                             ("done", "there is a tag done already"), ("no name", "cannot name a version")):
            with self.subTest(version=version):
                self.assertIn(why, self.start(version, "--no-look", "--said", "go", code=2))
        self.assertEqual(self.started(), [])

    def test_the_latest_look_at_the_plan_has_to_be_answered(self):
        self.planned(look=False)
        self.assertIn("Run veto look plan v1", self.start("v1", "--said", "go", code=2))
        self.write("looks/v1/plan-1.md", "Looks fine.\n")
        self.write("looks/v1/plan-2.task.md", "the second look\n")  # asked again, not answered yet
        out = self.start("v1", "--said", "go", code=2)
        self.assertIn("the latest look at the plan for v1 (number 2) is not answered yet", out)
        self.assertIn("veto look plan v1 --next", out)
        self.assertEqual(self.started(), [])
        self.write("looks/v1/plan-2.md", "Fine now.\n")
        self.start("v1", "--said", "go")

    def test_an_answer_given_before_the_advice_does_not_count(self):
        self.yes(self.planned().stat().st_mtime - 60)
        out = self.start("v1", "--item", "7", code=2)
        self.assertIn("the answer 7:e2 is older than the advice on the plan in .shared_agent/looks/v1/plan-1.md", out)
        self.assertEqual(self.started(), [])

    def test_one_answer_starts_one_version(self):
        self.planned()
        self.yes(self.planned("v2").stat().st_mtime + 60)
        self.start("v1", "--item", "7")
        self.assertIn("the answer 7:e2 was already used", self.start("v2", "--item", "7", code=2))
        self.assertEqual([entry["version"] for entry in self.started()], ["v1"])

    def test_a_new_version_replaces_the_open_one(self):
        self.planned(look=False)
        self.planned("v2", look=False)
        self.start("v1", "--no-look", "--said", "go")
        self.assertIn("It replaces v1, which was open and is not released: what was made for v1 counts for v2 now.",
                      self.start("v2", "--no-look", "--said", "go"))
        self.assertEqual(versions.open_version(self.project_.state().entries()), "v2")

    def test_it_starts_at_once_while_a_batch_is_being_tested(self):
        self.planned(look=False)
        self.project_.unguarded("commit", "--quiet", "--allow-empty", "-m", "outside")  # not looked at
        with self.project_.state().lock():
            done = subprocess.run(
                [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "start", "v1", "--no-look", "--said", "go"],
                cwd=self.project_.root, encoding="utf-8", errors="replace", capture_output=True,
                stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("waiting for another veto", done.stderr)
        self.assertEqual([entry["kind"] for entry in self.project_.state().entries()], ["init", "start"])


if __name__ == "__main__":
    unittest.main()
