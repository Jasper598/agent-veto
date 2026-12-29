"""`veto merge`: what goes into the main branch, how many test runs it takes, and what gets printed."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import helpers
import merge_helpers
from merge_helpers import BROKEN, answers, backs, good, waiting


class Batches(merge_helpers.ShopCase):
    def test_four_good_changes_take_one_test_run(self):
        project = self.shop()
        names = ["a", "b", "c", "d"]
        for name in names:
            project.work(name, good(name), "Add %s" % name)
        done = self.merge(project, *names)
        self.assertEqual(answers(done.stdout), dict.fromkeys(names, "in"))
        self.assertEqual(done.stdout.count("Testing "), 1)
        self.assertIn("Testing a, b, c, d ...", done.stdout)
        self.assertEqual(self.runs(), 1)
        self.assertEqual(self.tested.read_text(encoding="utf-8").split(), [project.rev()], "main is what was tested")
        self.assertEqual(project.git("log", "--first-parent", "--format=%s", "-4").split("\n"),
                         ["Add %s (%s)" % (name, name) for name in reversed(names)])
        entry = project.state().entries()[-1]
        self.assertEqual((entry["kind"], entry["branches"], entry["tested"], entry["owner"]),
                         ("in", names, True, None))
        self.assertEqual(waiting(project), [])
        self.assert_clean(project)
        self.assertEqual(project.git("status", "--porcelain"), "")

    def test_fine_alone_and_broken_together_sends_back_only_the_later_one(self):
        project = self.shop()
        project.work("t1", good("t1"))
        project.work("t2", {"price.py": "def discount(rate):\n    return 100 * (1 - rate / 100)\n",
                            "check_price.py": "import price\nassert price.discount(20) == 80\n"})
        project.work("t3", {"invoice.py": "import price\nTOTAL = price.discount(0.2)\n",
                            "check_invoice.py": "import invoice\nassert round(invoice.TOTAL) == 80, 'total'\n"})
        project.work("t4", good("t4"))
        done = self.merge(project, "t1", "t2", "t3", "t4", code=1)
        self.assertEqual(answers(done.stdout),
                         {"t1": "in", "t2": "in", "t3": "sent back: tests failed", "t4": "in"})
        self.assertEqual(self.runs(), 4)
        self.assertEqual(backs(project), [("t3", "tests")])
        back = [e for e in project.state().entries() if e["kind"] == "back"][0]
        self.assertEqual((back["commit"], back["detail"]), (project.rev("t3"), []))
        log = Path(back["log"])
        self.assertEqual(log.parent, project.root / ".shared_agent" / "logs")
        self.assertIn("AssertionError: total", log.read_text(encoding="utf-8", errors="replace"))
        # The reason, the log and its end come last, ready to be passed to the writer.
        after = done.stdout.split("\n--- t3 at %s was sent back: tests failed ---\n" % project.rev("t3")[:12])[1]
        self.assertIn(back["log"], after)
        self.assertIn("AssertionError: total", after)
        self.assertIn("$ " + merge_helpers.CHECKS, log.read_text(encoding="utf-8", errors="replace"))

        # The writer takes main in, fixes its own change, and it goes in.
        tree = project.worktree("t3")
        project.git("merge", "--quiet", "-m", "main into t3", "main", cwd=tree)
        project.work("t3", {"invoice.py": "import price\nTOTAL = price.discount(20)\n"})
        self.assertEqual(answers(self.merge(project, "t3").stdout), {"t3": "in"})

    def test_the_bad_one_in_front_in_the_middle_or_at_the_end(self):
        # position of the bad one -> full test runs: halving, main itself for the first, then the rest
        for bad, runs in ((0, 5), (1, 4), (3, 3)):
            with self.subTest(bad=bad):
                project = self.shop()
                names = ["n%d" % number for number in range(4)]
                for number, name in enumerate(names):
                    project.work(name, BROKEN if number == bad else good(name))
                self.tested.unlink(missing_ok=True)
                done = self.merge(project, *names, code=1)
                expected = {name: "in" for name in names}
                expected[names[bad]] = "sent back: tests failed"
                self.assertEqual(answers(done.stdout), expected)
                self.assertEqual(self.runs(), runs)
                self.assertEqual(waiting(project), [])

    def test_a_writer_goes_on_in_its_old_workspace(self):
        project = self.shop()
        project.work("a", good("a"))
        self.merge(project, "a")
        project.work("a", {"a.py": "VALUE = 1\nMORE = 2\n"})
        self.assertEqual(answers(self.merge(project, "a").stdout), {"a": "in"})
        self.assertIn("MORE", (project.root / "a.py").read_text(encoding="utf-8"))

    def test_without_names_everything_that_waits(self):
        project = self.shop()
        state = project.state()
        for name in ("a", "b"):
            state.hand_in(name, project.work(name, good(name)))  # as a run that was killed leaves them
        state.hand_in("bad", project.work("bad", BROKEN))
        done = self.merge(project, code=1)
        self.assertEqual(answers(done.stdout), {"a": "in", "b": "in", "bad": "sent back: tests failed"})
        self.assertNotIn("Also handled", done.stdout)

    def test_nothing_waiting(self):
        project = self.shop()
        done = self.merge(project)
        self.assertEqual(done.stdout, "Nothing is waiting.\n")
        self.assertEqual(self.runs(), 0)

    def test_what_is_in_main_already_counts_as_in(self):
        project = self.shop()
        project.git("branch", "old")
        done = self.merge(project, "old", "old")
        self.assertEqual(done.stdout, "old: in\n")
        self.assertEqual(self.runs(), 0)
        self.assertEqual(waiting(project), [])

    def test_names_that_look_alike_stay_two_changes(self):
        project = self.shop()
        project.work("team/fix", good("m"))
        project.work("team%2Ffix", good("n"))
        done = self.merge(project, "team/fix", "team%2Ffix")
        self.assertEqual(answers(done.stdout), {"team/fix": "in", "team%2Ffix": "in"})
        self.assertTrue((project.root / "m.py").exists() and (project.root / "n.py").exists())

    def test_main_checked_out_nowhere(self):
        project = self.shop()
        project.git("checkout", "--quiet", "-b", "elsewhere")
        tip = project.work("a", good("a"), at="main")
        self.merge(project, "a")
        self.assertTrue(project.repo().is_ancestor(tip, "refs/heads/main"))
        self.assertFalse((project.root / "a.py").exists())

    def test_main_checked_out_in_a_linked_worktree(self):
        project = self.shop()
        project.git("checkout", "--quiet", "-b", "elsewhere")
        linked = self.folder / "main here"
        project.git("worktree", "add", "--quiet", linked, "main")
        project.work("a", good("a"), at="main")
        self.merge(project, "a")
        self.assertTrue((linked / "a.py").exists())

    def test_half_a_line_from_a_power_cut(self):
        project = self.shop()
        with open(project.root / ".git" / "agent-veto" / "log.jsonl", "a", encoding="utf-8") as file:
            file.write('{"kind": "in", "ma')
        project.work("a", good("a"))
        project.work("b", good("b"))
        self.merge(project, "a")
        self.merge(project, "b")
        self.assertEqual([e["kind"] for e in project.state().entries()], ["init", "start", "in", "in"])

    def test_the_projects_own_hooks_do_not_run_in_the_temporary_checkouts(self):
        project = self.shop()
        project.work("a", good("a"))
        for name in ("post-checkout", "prepare-commit-msg", "commit-msg", "pre-merge-commit"):
            project.write(".git/hooks/" + name, "#!/bin/sh\nexit 1\n").chmod(0o755)
        self.assertEqual(answers(self.merge(project, "a").stdout), {"a": "in"})


class Testing(merge_helpers.ShopCase):
    def test_no_test_command_is_never_called_tested(self):
        project = self.shop(test=())
        project.work("a", good("a"))
        project.work("bad", BROKEN)
        done = self.merge(project, "a", "bad")
        self.assertEqual(answers(done.stdout), {"a": "in, not tested", "bad": "in, not tested"})
        self.assertNotIn("Testing", done.stdout)
        self.assertEqual(self.runs(), 0, "setup is only for the tests")
        self.assertIs(project.state().entries()[-1]["tested"], False)
        self.assertEqual(self.merge(project, "a").stdout, "a: in, not tested\n")

    def changed_during_the_first_round(self, text):
        """A project with `a`, `bad` and `b`; while `a` and `bad` are tested the settings become `text`."""
        new = self.folder / "new settings"
        project = self.shop()
        config = project.root / ".shared_agent" / "config.toml"
        swap = helpers.python_command("import os, sys; os.path.exists(sys.argv[1]) and os.replace(*sys.argv[1:])",
                                      new, config)
        old = config.read_text(encoding="utf-8").replace("setup = [", "setup = [%s, " % json.dumps(swap))
        config.write_text(old, encoding="utf-8")
        new.write_text(text(old), encoding="utf-8")
        project.work("a", good("a"))
        project.work("bad", BROKEN)
        project.work("b", good("b"))
        return project

    def test_the_settings_are_read_again_before_every_round(self):
        stricter = json.dumps([merge_helpers.CHECKS, helpers.missing("b.py")])
        project = self.changed_during_the_first_round(
            lambda old: old.replace("test = %s" % json.dumps([merge_helpers.CHECKS]), "test = " + stricter))
        done = self.merge(project, "a", "bad", "b", code=1)
        self.assertEqual(answers(done.stdout), {"a": "in", "bad": "sent back: tests failed",
                                                "b": "sent back: tests failed"})

    def test_settings_that_cannot_be_read_stop_before_the_next_round(self):
        project = self.changed_during_the_first_round(lambda old: old + "half a li\n")
        done = self.merge(project, "a", "bad", "b", code=2)
        self.assertIn(".shared_agent/config.toml cannot be read", done.stderr)
        self.assertEqual(answers(done.stdout), {"a": "in", "bad": "sent back: tests failed",
                                                "b": "still waiting in the queue"})
        self.assertEqual(waiting(project), ["b"])

    def test_every_setup_then_every_test_command_until_one_fails(self):
        step = "echo %s >> " + helpers.command(self.folder / "order")
        project = self.shop(setup=[step % "setup", "echo ready > made-by-setup"],
                            test=[step % "first" + " && " + helpers.present("made-by-setup"),
                                  helpers.missing("bad"), step % "last"])
        project.work("bad", {"bad": ""})
        self.merge(project, "bad", code=1)
        self.assertEqual((self.folder / "order").read_text(encoding="utf-8").split(),
                         ["setup", "first",  # the batch: stops at the command that failed
                          "setup", "first", "last"])  # main itself

    def test_no_git_variables_and_no_input(self):
        no_git = helpers.python_command("import os, sys; sys.exit(any(n.startswith('GIT_') for n in os.environ))")
        no_input = helpers.python_command("import sys; sys.exit(bool(sys.stdin.read()))")
        project = self.shop(test=[no_git, no_input])
        project.work("a", good("a"))
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_NAME": "x", "GIT_DIR": str(project.root / ".git")}):
            done = subprocess.run([sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "merge", "a"],
                                  cwd=project.root, input="something\n", encoding="utf-8", errors="replace",
                                  capture_output=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_output_goes_straight_to_the_log_and_only_its_end_is_printed(self):
        noise = helpers.python_command("for n in range(100): print('line', n)")
        gate = merge_helpers.Gate(self)
        project = self.shop(test=[noise, gate.command, merge_helpers.CHECKS])
        project.work("bad", BROKEN)
        process = self.start(project, "bad")
        gate.reached()
        # Still running, and the output is already in the file.
        (log,) = (project.root / ".shared_agent" / "logs").iterdir()
        self.assertRegex(log.name, r"^\d{4}-\d\d-\d\dT\d{6}\.\d{6}Z-[0-9a-f]{12}\.log$")
        self.assertIn("line 99\n", log.read_text(encoding="utf-8", errors="replace"))
        gate.open()
        out, _ = self.end(process, code=1)
        printed = out.split("Its last lines:\n")[1].splitlines()
        self.assertEqual(len(printed), 30)
        self.assertIn("broken on purpose", out)
        self.assertNotIn("line 50\n", out)


if __name__ == "__main__":
    unittest.main()
