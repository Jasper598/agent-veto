"""`veto look` (handbook 4.3): the CLIs in a throwaway clone, and the workspaces in Orca's sidebar."""

import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import helpers
from look_scene import LookCase, removal
from merge_helpers import WAIT, Pipe
from stand_ins import program_file

STOPPED = "stopped before it was done"


class Here(LookCase):
    def test_codex_reads_in_a_throwaway_clone_and_its_answer_is_kept(self):
        project = self.scene()
        before = self.untouched(project)
        out = self.look(project, "plan", "v1")
        [call] = self.calls()
        answer = self.looks_folder(project) / "plan-1.md"
        clone = Path(call["cwd"])
        self.assertEqual(call["argv"], [
            "exec", "-s", "read-only", "--ephemeral", "--skip-git-repo-check", "-m", "answers", "-c",
            "model_reasoning_effort=high", "-o", "%s.part" % answer, "-C", str(clone), "-"])
        self.assertEqual(call["stdin"], self.task(project, "plan-1"))
        self.assertEqual(call["head"], project.rev())
        self.assertNotIn(".shared_agent", call["files"])  # no earlier advice to copy from
        self.assertEqual(answer.read_text(encoding="utf-8"), "Advice from codex answers\n")
        self.assertFalse(answer.with_name("plan-1.md.part").exists())
        self.assertIn("Answered: .shared_agent/looks/v1/plan-1.md", out)
        self.assertTrue(clone.parent.name.startswith("veto-look-"))
        self.assert_no_clone()
        self.assertEqual(self.untouched(project), before)

    def test_claude_gets_the_logins_and_nothing_of_this_session(self):
        project = self.scene(advisers=("claude answers",))
        self.in_orca(project, repos=[])  # Orca's own variables are set, and it does not know the project
        here = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s", "CLAUDE_CODE_ENTRYPOINT": "cli",
                "ORCA_TERMINAL_HANDLE": "term", "GIT_DIR": "/nonexistent", "XDG_DATA_HOME": str(self.folder),
                "CLAUDE_CODE_OAUTH_TOKEN": "placeholder", "CLAUDE_CODE_USE_BEDROCK": "1",
                "ANTHROPIC_API_KEY": "placeholder"}
        with mock.patch.dict(os.environ, here):
            out = self.look(project, "plan", "v1")
        self.assertIn("Orca does not list this repository", out)
        [call] = self.calls()
        self.assertEqual(call["argv"], [
            "-p", "--restricted", "--strict-mcp-config", "--tools", "Read,Grep,Glob,Bash", "--allowedTools", "Read",
            "Grep", "Glob", "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)", "--no-session-persistence",
            "--model", "answers", "--effort", "high", "--output-format", "json"])
        self.assertEqual(call["head"], project.rev())
        for name in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT", "ORCA_TERMINAL_HANDLE",
                     "ORCA_AGENT_SESSION_ID", "ORCA_CLI_COMMAND", "GIT_DIR"):
            self.assertNotIn(name, call["env"])
        for name in ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "ANTHROPIC_API_KEY", "XDG_DATA_HOME",
                     "HOME", "PATH"):
            self.assertIn(name, call["env"])
        self.assertEqual(call["home"], str(helpers.HOME))
        answer = (self.looks_folder(project) / "plan-1.md").read_text(encoding="utf-8")
        self.assertEqual(answer, "Advice from claude answers\n")
        self.assertEqual(self.orca_calls(), [])
        self.assert_no_clone()

    def test_either_cli_alone_is_enough(self):
        for adviser, missing in (("codex", "claude"), ("claude", "codex")):
            self.stand_in(adviser)
            program_file(self.fakes, missing).unlink(missing_ok=True)
            project = self.scene(advisers=(adviser + " answers",))
            before = self.untouched(project)
            self.look(project, "plan", "v1")
            self.assertEqual(self.untouched(project), before)
            self.assert_no_clone()
        self.assertEqual([call["cli"] for call in self.calls()], ["codex", "claude"])
        out = self.look(self.scene(), "plan", "v1", code=2)  # the codex that the settings name is not there
        self.assertIn("codex cannot be run", out)

    def test_features_are_asked_about_at_the_same_time(self):
        project = self.two_features(advisers=("codex meets",))  # each waits for the other to be there
        self.look(project, "code", "v1", "--feature", "search=search", "--feature", "login=login")
        self.assertEqual(len(self.calls()), 2)
        for name in ("code-search-1", "code-login-1"):
            answer = (self.looks_folder(project) / (name + ".md")).read_text(encoding="utf-8")
            self.assertEqual(answer, "Advice from codex answers\n")
        self.assert_no_clone()

    def test_no_answer_is_not_taken_for_one(self):
        for adviser, why in (("claude errors", "claude failed: Not logged in"),
                             ("claude silent", "claude gave no answer"),
                             ("claude garbled", "claude gave no answer"),
                             ("claude fails", "claude ended with 1: no credit left"),
                             ("codex silent", "codex wrote no answer")):
            with self.subTest(adviser=adviser):
                project = self.scene(advisers=(adviser,))
                self.assertIn(why, self.look(project, "plan", "v1", code=2))
                self.assertFalse((self.looks_folder(project) / "plan-1.md").exists())
        self.assert_no_clone()

    def test_next_asks_another_adviser_with_the_very_same_task(self):
        project = self.scene(advisers=("codex fails", "claude answers"))
        looked_at = project.rev()
        out = self.look(project, "plan", "v1", code=2)
        self.assertIn("no answer for 1 of 1", out)
        self.assertIn("codex ended with 1: no credit left", out)
        self.assertIn("veto look plan v1 --next asks the next adviser", out)
        folder = self.looks_folder(project)
        self.assertEqual((folder / "plan-1.md.part").read_text(encoding="utf-8"), "half an ans")  # it does not count
        self.assertFalse((folder / "plan-1.md").exists())
        first = self.task(project, "plan-1")
        project.write(".shared_agent/plans/v1.md", "Something else.\n")
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "main moved")
        self.look(project, "plan", "v1", "--next")
        self.assertEqual(self.task(project, "plan-2"), first)
        second = self.calls()[1]
        self.assertEqual((second["cli"], second["stdin"], second["head"]), ("claude", first, looked_at))
        self.assertEqual((folder / "plan-2.md").read_text(encoding="utf-8"), "Advice from claude answers\n")
        entry = self.record(project)[-1]
        self.assertEqual((entry["main"], entry["since"]), (looked_at, None))
        self.assertEqual([(p["agent"], p["model"], p["answer_file"]) for p in entry["parts"]],
                         [("claude", "answers", ".shared_agent/looks/v1/plan-2.md")])

    def test_next_does_not_ask_again_what_was_answered(self):
        project = self.two_features(advisers=("codex picky", "claude answers"))  # picky fails on search.py
        self.look(project, "code", "v1", "--feature", "search=search", "--feature", "login=login", code=2)
        login = self.record(project)[-1]["parts"][1]
        out = self.look(project, "code", "v1", "--next")
        self.assertIn("Answered already, so not asked again: .shared_agent/looks/v1/code-login-1.md", out)
        self.assertEqual([call["cli"] for call in self.calls()], ["codex", "codex", "claude"])
        search, carried = self.record(project)[-1]["parts"]
        self.assertEqual(carried, login)
        self.assertEqual((search["feature"], search["agent"], search["answer_file"]),
                         ("search", "claude", ".shared_agent/looks/v1/code-search-2.md"))

    def hanging(self):
        """A project whose adviser hangs with a child of its own, and the pipe that both hold open."""
        project = self.scene(advisers=("codex hangs",))
        pipe = Pipe(self)
        (self.fakes / "pipe").write_text(str(pipe.port), encoding="utf-8")
        return project, pipe

    def test_after_the_time_limit_the_advisers_and_their_clone_are_gone(self):
        project, pipe = self.hanging()
        before = self.untouched(project)
        process = helpers.python("import sys, veto; from vetolib import look; look.TIMEOUT = 5; "
                                 "sys.exit(veto.main(sys.argv[1:]))", "-C", project.root, "look", "plan", "v1")
        pipe.started()
        code, out, err = helpers.finish(process)
        self.assertEqual(code, 2, out + err)
        self.assertIn("no answer within", err)
        pipe.gone()  # the adviser and what it started
        self.assert_no_clone()
        self.assertEqual(self.untouched(project), before)

    def test_told_to_stop_it_stops_the_advisers_and_removes_their_clone(self):
        project, pipe = self.hanging()
        before = self.untouched(project)
        process = subprocess.Popen(
            [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "look", "plan", "v1"], cwd=project.root,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, **helpers.to_be_stopped())
        self.addCleanup(process.kill)
        pipe.started()
        helpers.interrupt(process, signal.SIGTERM)
        out, err = process.communicate(timeout=WAIT)
        self.assertEqual(process.returncode, 2, out + err)
        self.assertIn(STOPPED, err)
        self.assertNotIn("Traceback", err)
        pipe.gone()
        self.assert_no_clone()
        self.assertEqual(self.untouched(project), before)


class InOrca(LookCase):
    def test_each_feature_gets_a_workspace_of_its_own(self):
        project = self.two_features(advisers=("codex gpt-x",))
        self.in_orca(project)
        before = self.untouched(project)
        out = self.look(project, "code", "v1", "--feature", "search=search", "--feature", "the login=login",
                        "--name", "Code of v1")
        folder = self.looks_folder(project)
        first, second = self.orca_calls()
        self.assertEqual(first["argv"], [
            "orchestration", "worker-start", "--environment", "local", "--worktree", "new-child", "--repo",
            "id:repo-1", "--base-branch", project.rev(), "--name", "look-v1-code1-1", "--display-name",
            "Code of v1 · search · gpt-x", "--setup", "skip", "--agent", "codex", "--model", "gpt-x", "--effort",
            "high", "--task-title", "Code of v1 · search", "--spec-file", str(folder / "code-search-1.task.md"),
            "--json"])
        self.assertEqual(second["argv"][11], "look-v1-code2-1")
        self.assertEqual(second["argv"][13], "Code of v1 · the login · gpt-x")
        self.assertEqual(first["looks_on_record"], 1)  # on record before anybody is asked
        task = self.task(project, "code-search-1")
        answer = folder / "code-search-1.md"
        self.assertTrue(task.endswith("you could not check.\nWrite your whole answer to the file %s.part, then rename "
                                      "it to %s, and finish with one line.\n" % (answer, answer)), task[-300:])
        self.assertEqual(first["spec"], task)
        workspaces = [str(self.fakes / "workspace 1"), str(self.fakes / "workspace 2")]
        self.assertEqual([(p["dispatch"], p["workspace"]) for p in self.record(project)[-1]["parts"]],
                         [("ctx_1", workspaces[0]), ("ctx_2", workspaces[1])])
        for workspace in workspaces:
            self.assertIn(removal(workspace), out)
        self.assertEqual(self.calls(), [])  # no CLI runs here
        self.assert_no_clone()
        self.assertEqual(self.untouched(project), before)

    def test_a_start_that_fails_is_recorded_and_next_asks_only_that_again(self):
        project = self.two_features(advisers=("codex gpt-x", "claude opus-x"))
        self.in_orca(project, "ok", "fail")
        looked_at = project.rev()
        out = self.look(project, "code", "v1", "--feature", "search=search", "--feature", "login=login", code=2)
        self.assertIn("Orca did not start the adviser for the code of v1, feature login: agent_start: the agent did "
                      "not come up", out)
        self.assertIn("Nothing runs here instead. Those that did start go on.", out)
        workspaces = [str(self.fakes / ("workspace %d" % n)) for n in (1, 2, 3)]
        self.assertIn("Orca left a workspace behind. Remove it: " + removal(workspaces[1]), out)
        search, login = self.record(project)[-1]["parts"]
        self.assertEqual([(p["dispatch"], p["workspace"]) for p in (search, login)],
                         [("ctx_1", workspaces[0]), ("ctx_2", workspaces[1])])

        folder = self.looks_folder(project)
        (folder / "code-search-1.md").write_text("Advice.\n", encoding="utf-8")  # the one that started answers
        project.write(".shared_agent/plans/v1.md", "A different plan.\n")
        self.merge(project, "extra", {"extra.py": "E\n"})
        task = self.task(project, "code-login-1")
        out = self.look(project, "code", "v1", "--next")
        self.assertIn("Answered already, so not asked again: .shared_agent/looks/v1/code-search-1.md", out)
        [_, _, third] = self.orca_calls()
        argv = dict(zip(third["argv"][2::2], third["argv"][3::2]))
        self.assertEqual((argv["--agent"], argv["--model"], argv["--base-branch"], argv["--name"],
                          argv["--task-title"]),
                         ("claude", "opus-x", looked_at, "look-v1-code2-2", "Look: v1 code · login"))
        self.assertEqual(third["spec"], task.replace("code-login-1.md", "code-login-2.md"))
        entry = self.record(project)[-1]
        self.assertEqual(entry["main"], looked_at)
        self.assertEqual(self.record(project)[1]["parts"], [search, login])  # the old workspace stays on record
        self.assertEqual(entry["parts"][0], search)
        self.assertEqual((entry["parts"][1]["workspace"], entry["parts"][1]["answer_file"]),
                         (workspaces[2], ".shared_agent/looks/v1/code-login-2.md"))
        self.assertEqual(self.calls(), [])

    def test_what_orca_says_when_it_refuses_is_passed_on(self):
        project = self.scene()
        self.in_orca(project, "refused")
        out = self.look(project, "plan", "v1", code=2)
        self.assertIn("Orca did not start the adviser for the plan of v1: Orca is not running", out)
        self.assertEqual(self.record(project)[-1]["parts"][0]["workspace"], None)
        self.assertEqual(self.calls(), [])

    def test_an_orca_without_json_in_its_list_is_read_as_text(self):
        project = self.scene()
        self.in_orca(project, no_json=True)
        self.look(project, "plan", "v1")
        self.assertEqual(len(self.orca_calls()), 1)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
