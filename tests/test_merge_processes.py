"""`veto merge`: several at once, and test processes that have to be stopped."""

import shlex
import signal
import unittest

import merge_helpers
from merge_helpers import BROKEN, answers, backs, good, waiting


class OneAfterAnother(merge_helpers.ShopCase):
    def setUp(self):
        super().setUp()
        self.gate = merge_helpers.Gate(self.folder)

    def held(self, project, name):
        """Start `veto merge name` and stop it in the middle of its test run."""
        process = self.start(project, name)
        self.gate.reached()
        return process

    def join(self, project, name):
        """Start `veto merge name` while another one holds the lock."""
        process = self.start(project, name)
        self.queued(process)
        return process

    def test_five_writers_finishing_during_a_test_run_share_the_next_one(self):
        project = self.shop(setup=[self.gate.command])
        names = ["p%d" % number for number in range(5)]
        for name in names:
            project.work(name, good(name))
        processes = [self.held(project, names[0])]
        processes += [self.join(project, name) for name in names[1:]]
        self.gate.open()
        for name, process in zip(names, processes):
            out, _ = self.end(process)
            self.assertEqual(answers(out), {name: "in"})
        self.assertEqual(self.runs(), 2)
        # The one that did the work mentions the others.
        self.assertEqual(backs(project), [])
        self.assert_clean(project)

    def test_the_exit_code_is_about_ones_own_branches_only(self):
        project = self.shop(setup=[self.gate.command])
        project.work("a", good("a"))
        project.work("b", good("b"))
        project.work("bad", BROKEN)
        first = self.held(project, "a")
        others = {name: self.join(project, name) for name in ("b", "bad")}
        self.gate.open()
        out, _ = self.end(first)
        self.assertEqual(answers(out), {"a": "in"})
        self.assertIn("Also handled, handed in by others: b (in), bad (sent back: tests failed)\n", out)
        self.assertNotIn("broken on purpose", out)
        self.assertEqual(answers(self.end(others["b"])[0]), {"b": "in"})
        out, _ = self.end(others["bad"], code=1)
        self.assertEqual(answers(out), {"bad": "sent back: tests failed"})
        self.assertIn("broken on purpose", out)

    def test_a_new_draft_handed_in_while_the_old_one_is_tested(self):
        project = self.shop(setup=[self.gate.command])
        project.work("x", good("x"))
        first = self.held(project, "x")
        project.work("x", {"x.py": "VALUE = 1\nSECOND = 2\n"})
        second = self.join(project, "x")
        self.gate.open()
        self.assertEqual(answers(self.end(first)[0]), {"x": "in"})
        self.assertEqual(answers(self.end(second)[0]), {"x": "in"})
        self.assertIn("SECOND", (project.root / "x.py").read_text())
        self.assertEqual(self.runs(), 2)

    def test_the_old_draft_is_good_and_the_new_one_bad(self):
        project = self.shop(setup=[self.gate.command])
        project.work("x", good("x"))
        first = self.held(project, "x")
        project.work("x", BROKEN)
        second = self.join(project, "x")
        self.gate.open()
        self.assertEqual(answers(self.end(first)[0]), {"x": "in"})
        self.assertEqual(answers(self.end(second, code=1)[0]), {"x": "sent back: tests failed"})
        self.assertEqual(backs(project), [("x", "tests")])

    def test_a_fix_on_top_of_a_bad_draft_brings_that_one_in_too(self):
        project = self.shop(setup=[self.gate.command])
        project.work("x", BROKEN)
        first = self.held(project, "x")
        project.work("x", {"check_broken.py": "\n"})
        second = self.join(project, "x")
        self.gate.open()
        # The one that did the work found the old draft bad, then let the fixed one in: it is in main.
        self.assertEqual(answers(self.end(first)[0]), {"x": "in"})
        self.assertEqual(answers(self.end(second)[0]), {"x": "in"})
        self.assertEqual(backs(project), [("x", "tests")])

    def test_a_draft_that_a_newer_one_replaced_before_its_turn(self):
        project = self.shop(setup=[self.gate.command])
        project.work("a", good("a"))
        project.work("x", good("x"))
        first = self.held(project, "a")
        old = self.join(project, "x")
        project.git("commit", "--quiet", "--amend", "-m", "written anew", cwd=project.worktree("x"))
        new = self.join(project, "x")
        self.gate.open()
        self.end(first)
        self.assertEqual(answers(self.end(old)[0]), {"x": "not judged: a newer draft of this branch replaced it"})
        self.assertEqual(answers(self.end(new)[0]), {"x": "in"})
        self.assertEqual(self.runs(), 2)


class TestProcesses(merge_helpers.ShopCase):
    def setUp(self):
        super().setUp()
        self.alive = merge_helpers.Pipe(self.folder / "alive")
        self.hang = "if [ -f hang ]; then %s; fi" % self.alive.hang()

    def test_too_slow_stops_the_command_and_its_children_and_sends_back(self):
        project = self.shop(test=[self.hang, merge_helpers.CHECKS], test_minutes=0.05)
        project.work("a", good("a"))
        project.work("slow", {"hang": ""})
        done = self.merge(project, "a", "slow", code=1)
        self.assertEqual(answers(done.stdout), {"a": "in", "slow": "sent back: tests failed"})
        back = [e for e in project.state().entries() if e["kind"] == "back"][0]
        self.assertEqual(len(back["detail"]), 1)
        self.assertIn("stopped after 0.05 minutes (test_minutes), while running: if", back["detail"][0])
        self.assertIn(back["detail"][0], done.stdout)
        self.alive.started()
        self.alive.gone()
        self.assert_clean(project)

    def test_the_minutes_are_for_all_commands_together(self):
        project = self.shop(setup=["sleep 1.2"], test=["sleep 1.2"], test_minutes=0.03)  # 1.8 seconds
        project.work("a", good("a"))
        done = self.merge(project, "a", code=2)  # main itself is as slow
        self.assertIn("test_minutes", done.stderr)

    def interrupted(self, number):
        project = self.shop(test=[self.hang])
        before = project.rev()
        project.work("slow", {"hang": ""})
        process = self.start(project, "slow")
        self.alive.started()
        process.send_signal(number)
        out, err = self.end(process, code=2)
        self.assertIn("stopped before it was done", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(answers(out), {"slow": "still waiting in the queue"})
        self.alive.gone()
        self.assert_clean(project)
        self.assertEqual((project.rev(), waiting(project), backs(project)), (before, ["slow"], []))

    def test_sigterm_leaves_no_process_and_no_checkout(self):
        self.interrupted(signal.SIGTERM)

    def test_ctrl_c_leaves_no_process_and_no_checkout(self):
        self.interrupted(signal.SIGINT)

    def test_what_a_run_leaves_running_is_stopped(self):
        left = "exec 9>%s; sleep 600 & echo started >&9" % self.alive.quoted
        project = self.shop(test=[left])
        project.work("a", good("a"))
        self.merge(project, "a")
        self.alive.started()
        self.alive.gone()

    def test_what_setup_starts_is_still_there_for_the_tests(self):
        pid = shlex.quote(str(self.folder / "pid"))
        project = self.shop(setup=["sleep 600 & echo $! > " + pid], test=["kill -0 $(cat %s)" % pid])
        project.work("a", good("a"))
        self.merge(project, "a")


if __name__ == "__main__":
    unittest.main()
