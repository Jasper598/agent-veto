"""`veto merge`: several at once, and test processes that have to be stopped."""

import signal
import unittest

import helpers
import merge_helpers
from merge_helpers import BROKEN, answers, backs, good, waiting

# `veto merge slow`, with a signal that arrives at exactly one chosen moment.
SIGNALLED = """
import os, runpy, signal, subprocess, sys, time
from vetolib import merge, proc, state
from vetolib.repo import Repo
number, moment, mark = int(sys.argv[1]), sys.argv[2], sys.argv[3]

def signal_after(owner, name, wanted, nth=1, first=lambda: None):
    real, seen = getattr(owner, name), []
    def signalled(*args, **options):
        result = real(*args, **options)
        if wanted(args, options):
            seen.append(None)
            if len(seen) == nth:
                first()
                signal.raise_signal(number)  # os.kill() would end the process outright on Windows
        return result
    setattr(owner, name, signalled)

def is_note(args, options):
    return args[0].parent.name == "checkouts"

def until_it_runs():  # until the command has a child of its own
    while not os.path.exists(mark):
        time.sleep(0.01)

if moment == "the command has started, Popen has not returned":
    if os.name == "nt":  # a command starts suspended there: it runs once proc.popen() has put it in its job
        signal_after(proc, "popen", lambda args, options: mark in args[0], first=until_it_runs)
    else:
        signal_after(subprocess.Popen, "__init__", lambda args, options: mark in str(args[1]),  # the test command
                     first=until_it_runs)
elif moment == "the checkout to combine in is on record, not yet made":
    signal_after(state, "_write_json", is_note)
elif moment == "the checkout to test in is on record, not yet made":
    signal_after(state, "_write_json", is_note, nth=2)
elif moment == "the checkout to combine in has just been made":
    signal_after(Repo, "git", lambda args, options: "worktree" in args and "add" in args)
elif moment == "the first process of a finished run has been stopped":
    signal_after(merge, "kill_group", lambda args, options: True)
sys.argv = ["veto.py", "merge", "slow"]
runpy.run_path(os.path.join(os.path.dirname(merge.__file__), "..", "veto.py"), run_name="__main__")
"""


class OneAfterAnother(merge_helpers.ShopCase):
    def setUp(self):
        super().setUp()
        self.gate = merge_helpers.Gate(self)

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
        self.assertIn("SECOND", (project.root / "x.py").read_text(encoding="utf-8"))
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
        self.alive = merge_helpers.Pipe(self)
        self.hang = self.alive.hang("--when", "hang")  # in the branches that have a file "hang"

    def test_too_slow_stops_the_command_and_its_children_and_sends_back(self):
        minutes = 0.15 if helpers.WINDOWS else 0.05  # programs take longer to start on Windows
        project = self.shop(test=[self.hang, merge_helpers.CHECKS], test_minutes=minutes)
        project.work("a", good("a"))
        project.work("slow", {"hang": ""})
        done = self.merge(project, "a", "slow", code=1)
        self.assertEqual(answers(done.stdout), {"a": "in", "slow": "sent back: tests failed"})
        back = [e for e in project.state().entries() if e["kind"] == "back"][0]
        self.assertEqual(len(back["detail"]), 1)
        self.assertIn("stopped after %g minutes (test_minutes), while running: %s" % (minutes, self.hang),
                      back["detail"][0])
        self.assertIn(back["detail"][0], done.stdout)
        self.alive.started()
        self.alive.gone()
        self.assert_clean(project)

    def test_the_minutes_are_for_all_commands_together(self):
        sleep = helpers.python_command("import time; time.sleep(1.2)")
        project = self.shop(setup=[sleep], test=[sleep], test_minutes=0.03)  # 1.8 seconds
        project.work("a", good("a"))
        done = self.merge(project, "a", code=2)  # main itself is as slow
        self.assertIn("test_minutes", done.stderr)

    def interrupted(self, number):
        project = self.shop(test=[self.hang])
        before = project.rev()
        project.work("slow", {"hang": ""})
        process = self.start(project, "slow")
        self.alive.started()
        helpers.interrupt(process, number)  # either of the two is Ctrl-Break on Windows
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

    def signalled(self, number, moment, test):
        """`veto merge slow` gets `number` at `moment`. Nothing may be left, and nothing decided."""
        project = self.shop(test=test)
        before = project.rev()
        project.work("slow", {"hang": ""})
        process = helpers.python(SIGNALLED, int(number), moment, self.folder / "mark", cwd=project.root)
        self.addCleanup(process.kill)
        out, err = process.communicate(timeout=merge_helpers.WAIT)
        self.assertEqual(process.returncode, 2, out + err)
        self.assertIn("stopped before it was done", err)
        self.assertEqual(answers(out), {"slow": "still waiting in the queue"})
        self.assert_clean(project)
        self.assertEqual(list((project.root / ".git" / "agent-veto" / "checkouts").iterdir()), [])
        self.assertEqual((project.rev(), waiting(project), backs(project)), (before, ["slow"], []))

    def test_a_signal_while_a_command_is_being_started(self):
        for number in (signal.SIGINT, signal.SIGTERM, *([signal.SIGBREAK] if helpers.WINDOWS else [])):
            with self.subTest(number=number):
                self.setUp()
                command = self.alive.hang("--mark", self.folder / "mark")
                self.signalled(number, "the command has started, Popen has not returned", [command])
                self.alive.started()
                self.alive.gone()

    def test_a_signal_around_the_temporary_checkouts(self):
        for moment in ("the checkout to combine in is on record, not yet made",
                       "the checkout to combine in has just been made",
                       "the checkout to test in is on record, not yet made"):
            with self.subTest(moment=moment):
                self.setUp()
                self.signalled(signal.SIGTERM, moment, ["exit 0"])

    def test_a_signal_lets_nothing_in_where_there_are_no_tests(self):
        self.signalled(signal.SIGTERM, "the checkout to combine in has just been made", [])

    def test_a_signal_while_clearing_up_after_a_run(self):
        self.signalled(signal.SIGTERM, "the first process of a finished run has been stopped", [self.alive.leave()])
        self.alive.started()
        self.alive.gone()

    @unittest.skipIf(helpers.WINDOWS, "Windows hands no signal handlers or blocked signals to programs")
    def test_the_test_commands_can_still_be_stopped_by_sigterm(self):
        code = ("import signal, sys; sys.exit(signal.getsignal(signal.SIGTERM) != signal.SIG_DFL or "
                "bool(signal.pthread_sigmask(signal.SIG_BLOCK, [])))")
        project = self.shop(test=[helpers.python_command(code)])
        project.work("a", good("a"))
        self.merge(project, "a")

    def test_what_a_run_leaves_running_is_stopped(self):
        project = self.shop(test=[self.alive.leave()])
        project.work("a", good("a"))
        self.merge(project, "a")
        self.alive.started()
        self.alive.gone()

    def test_what_setup_starts_is_still_there_for_the_tests(self):
        beat = self.folder / "beat"
        project = self.shop(setup=[self.alive.command("serve", beat)], test=[self.alive.command("served", beat)])
        project.work("a", good("a"))
        self.merge(project, "a")


if __name__ == "__main__":
    unittest.main()
