"""A name and a role_prompt for every AI, [lead], writers over an API, the rules of the project, [policy], the fast
test and the docs-only switch of veto merge, what veto release runs then, --adviser, and veto write (vetolib/config.py,
agents.py, write.py, merge.py, door.py, release.py, start.py, look.py, versions.py).

The API is a server on 127.0.0.1, and keys are put together while the tests run, so this file holds none.
"""

import json
import os
import sys
import time
import unittest
from datetime import datetime
from unittest import mock

import helpers
from look_scene import LookCase
from merge_helpers import BROKEN, CHECKS, FILES, ShopCase, answers, good
from stand_ins import FakeOrca, asked, only_tools, program, program_file, said
from test_agents import ORCA_CATALOG, Provider, completion
from vetolib import agents, config, safe_mode, versions
from vetolib.repo import Attention

KEY = "sk-" + "a1B2c3D4" * 4  # looks like a key
PLAIN = "zz" + "plainwriterkey" * 2  # a key that looks like nothing
VARIABLE = "VETO_TEST_WRITER_KEY"
GREET = [{"action": "write", "path": name, "content": text} for name, text in good("greet").items()]


def answer(*changes, title="Add a greeting module", reason="stop"):
    """A reply of the Provider in which the writer asks for `changes`."""
    return 200, {}, completion(json.dumps({"commit_title": title, "changes": list(changes)}), reason)


def write(path, content="x\n"):
    return {"action": "write", "path": path, "content": content}


def entries(project, kind):
    return [entry for entry in project.state().entries() if entry["kind"] == kind]


# --- the settings


class Settings(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project()

    def load(self, **settings):
        self.project_.configure(**settings)
        return config.load(self.project_.repo())

    def test_roles_lead_rules_policy_and_the_fast_test_are_read(self):
        settings = self.load()
        self.assertEqual((settings.lead, settings.fast_test, settings.rules, settings.docs_globs),
                         (None, [], [], list(config.DOCS_GLOBS)))
        self.assertEqual(settings.policy.to_dict(), {"skip_tests_for_docs": False, "use_fast_test_on_merge": True,
                                                     "require_plan_look": True, "require_code_look": True})
        settings = self.load(
            test=["make test"], fast_test=["make quick"], docs_globs=["*.txt"],
            lead={"api_base": "https://lead.invalid/v1", "model": "m", "api_key_env": "L_KEY", "name": "Lead",
                  "role_prompt": "Plan.\nNever write code."},
            writers=[{"api_base": "http://127.0.0.1:1/v1", "model": "w", "api_key_env": "W_KEY", "name": "Writer",
                      "role_prompt": "Be brief."}, {"command": "write-it", "name": "Scripted"}],
            advisers=[{"agent": "codex", "model": "m", "name": "Critic"}],
            policy={"skip_tests_for_docs": True, "require_plan_look": False},
            rules=[{"text": "Keep it simple."}, {"id": "r1", "text": "Add no dependency.", "scope": "writers",
                                                 "enabled": False}, {"text": "Cite lines.", "scope": "advisers"}])
        self.assertEqual(settings.writers[0].to_dict(), {
            "mode": "api", "name": "Writer", "role_prompt": "Be brief.", "agent": "api", "model": "w", "effort": "",
            "command": "", "api_base": "http://127.0.0.1:1/v1", "api_key_env": "W_KEY"})
        self.assertEqual((settings.lead.mode, settings.lead.name, settings.lead.role_prompt),
                         ("api", "Lead", "Plan.\nNever write code."))
        self.assertEqual(config.key_variables(settings), {"L_KEY", "W_KEY"})  # what tests and tools never get
        self.assertEqual(settings.policy.to_dict(), {"skip_tests_for_docs": True, "use_fast_test_on_merge": True,
                                                     "require_plan_look": False, "require_code_look": True})
        self.assertEqual([rule.to_dict() for rule in settings.rules], [  # no id is taken twice
            {"id": "r2", "text": "Keep it simple.", "enabled": True, "scope": "all"},
            {"id": "r1", "text": "Add no dependency.", "enabled": False, "scope": "writers"},
            {"id": "r3", "text": "Cite lines.", "enabled": True, "scope": "advisers"}])
        self.assertEqual((settings.fast_test, settings.docs_globs), (["make quick"], ["*.txt"]))
        self.assertIsNone(self.load(lead={"name": "", "model": ""}).lead)  # nothing set

    def test_what_is_wrong_is_refused_without_showing_a_key(self):
        row = {"command": "w"}
        for settings, part in (
                ({"writers": [{**row, "name": "2"}]}, "writers[1].name must not be a number"),
                ({"advisers": [{**row, "name": " 12 "}]}, "advisers[1].name must not be a number"),
                ({"lead": {**row, "name": "n" * 81}}, "lead.name must not be longer than 80"),
                ({"writers": [{**row, "name": "a\nb"}]}, "writers[1].name must not hold control characters"),
                ({"writers": [{**row, "role_prompt": "x" * 2001}]}, "role_prompt must not be longer than 2000"),
                ({"advisers": [{**row, "role_prompt": "Use " + KEY}]}, "advisers[1].role_prompt looks like it holds"),
                ({"writers": [{**row, "name": KEY}]}, "writers[1].name looks like it holds"),
                ({"rules": [{"text": "Send " + KEY}]}, "rules[1].text looks like it holds"),
                ({"rules": [{"id": KEY, "text": "t"}]}, "rules[1].id looks like it holds"),
                ({"rules": [{"text": "t" * 501}]}, "rules[1].text must not be longer than 500"),
                ({"rules": [{"id": "a", "text": "t"}, {"id": "a", "text": "u"}]}, "rules[2].id is that of an earlier"),
                ({"rules": [{"id": "a b", "text": "t"}]}, "rules[1].id must be 1 to 40"),
                ({"rules": [{"text": "t", "scope": "lead"}]}, 'rules[1].scope must be "all" or "writers" or'),
                ({"rules": [{"text": "t", "enabled": "yes"}]}, "rules[1].enabled must be true or false"),
                ({"rules": [{"id": "a"}]}, "rules[1].text is missing"),
                ({"policy": {"skip_all": True}}, "unknown setting policy.skip_all"),
                ({"policy": {"require_code_look": "no"}}, "policy.require_code_look must be true or false"),
                ({"fast_test": ["make quick"]}, "fast_test requires test (the full test suite for veto release)"),
                ({"test": ["t"], "fast_test": [""]}, "fast_test must be a list of commands"),
        ):
            with self.subTest(part=part):
                with self.assertRaises(Attention) as caught:
                    self.load(**settings)
                self.assertIn(part, str(caught.exception))
                self.assertNotIn(KEY[3:11], str(caught.exception))

    def test_a_writer_or_adviser_is_picked_by_its_number_or_by_a_name_that_only_it_has(self):
        rows = [config.Agent("codex", "m", name=name) for name in ("A", "B", "B")]
        self.assertEqual(config.pick(rows, "3", "adviser"), (2, rows[2]))
        self.assertEqual(config.pick(rows, "A", "writer"), (0, rows[0]))
        for chosen, part in (("B", 'called "B": give its number instead, 2 or 3'), ("4", "there is no writer 4"),
                             ("0", 'no writer called "0"'), ("a", 'no writer called "a"'), ("", "no writer called")):
            with self.subTest(chosen=chosen), self.assertRaisesRegex(Attention, part):
                config.pick(rows, chosen, "writer")

    def test_saving_keeps_what_the_door_checks_and_writes_the_rest(self):
        self.project_.configure(setup=["echo setup"], test=["echo test"], fast_test=["echo fast"], test_minutes=7,
                                secrets_ok=["tests/fixtures/*"], generated=["*.lock"], docs_globs=["*.md"],
                                lead={"agent": "claude", "model": "m", "name": "Lead"},
                                rules=[{"text": "Keep it simple."}])
        repo = self.project_.repo()
        before = config.load(repo)
        role_prompt = 'First line.\nSecond "quoted" line, C:\\path and \\n.\n\n"""Last."""'
        after = config.save_panel_settings(
            repo, advisers=before.advisers, policy={"skip_tests_for_docs": True},
            writers=[{"mode": "api", "api_base": "http://127.0.0.1:11434/v1", "model": "qwen", "name": "Local",
                      "role_prompt": role_prompt}])
        for name in ("base", "setup", "test", "fast_test", "test_minutes", "secrets_ok", "generated", "docs_globs"):
            self.assertEqual(getattr(after, name), getattr(before, name), name)
        self.assertEqual((after.writers[0].mode, after.writers[0].role_prompt), ("api", role_prompt))
        self.assertEqual((after.lead.name, [rule.text for rule in after.rules]), ("Lead", ["Keep it simple."]))
        self.assertTrue(after.policy.skip_tests_for_docs)
        emptied = config.save_panel_settings(repo, writers=after.writers, advisers=after.advisers, lead=None,
                                             rules=[])
        self.assertEqual((emptied.lead, emptied.rules, emptied.policy), (None, [], after.policy))
        kept = (self.project_.root / config.PATH).read_bytes()
        for more in ({"writers": [{"command": "w", "role_prompt": KEY}]}, {"rules": [{"text": KEY}]},
                     {"writers": [{"command": "w", "name": "7"}]}, {"policy": {"skip_all": True}}):
            with self.subTest(more=more), self.assertRaises(Attention) as caught:
                config.save_panel_settings(repo, **{"writers": emptied.writers, "advisers": emptied.advisers, **more})
            self.assertNotIn(KEY[3:11], str(caught.exception))
        self.assertEqual((self.project_.root / config.PATH).read_bytes(), kept)  # nothing was written


class Catalog(helpers.TestCase):
    def test_what_orca_has_installed_and_what_it_has_models_for_are_put_together(self):
        fakes = self.folder / "fakes"
        fakes.mkdir()
        path = only_tools(fakes)
        program(fakes, "orca", ORCA_CATALOG)
        project = self.project()
        (fakes / "catalog.json").write_text(json.dumps({"hangs": False, "replies": [
            [["repo", "list"], {"repos": [{"id": "repo-1", "path": str(project.root)}]}],
            [["agent", "installed"], {"agents": [{"id": "claude", "name": "Claude"}]}],
            [["agent", "models"], [{"agent": "codex", "models": [{"id": "gpt-6"}]}]]]}), encoding="utf-8")
        environment = {name: value for name, value in os.environ.items() if not name.startswith("ORCA_")}
        environment.update(PATH=path, ORCA_CLI_COMMAND=str(program_file(fakes, "orca")),
                           ORCA_AGENT_SESSION_ID="session-1")
        with mock.patch.dict(os.environ, environment, clear=True):
            catalog = agents.discover_catalog(project.repo())
        self.assertEqual({entry["agent"]: [model["id"] for model in entry["models"]] for entry in catalog["installed"]},
                         {"claude": [], "codex": ["gpt-6"]})


# --- veto write


class Writing(ShopCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {VARIABLE: KEY})
        patch.start()
        self.addCleanup(patch.stop)
        self.task = self.folder / "task.md"
        self.task.write_text("Add a greeting module.\n", encoding="utf-8")

    def scene(self, *replies, **settings):
        """A shop with one writer over an API that gives `replies` in turn."""
        self.provider = Provider(self, *replies)
        row = {"api_base": self.provider.base, "model": "some-model", "api_key_env": VARIABLE, "name": "Api writer",
               "role_prompt": "Change as little as you can."}
        return self.shop(writers=[row], **settings)

    def write_(self, project, *args, code=0, branch="greeting"):
        done = project.veto("write", branch, "--task-file", self.task, *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def test_an_api_writer_gets_its_role_and_rules_and_what_it_commits_gets_in(self):
        project = self.scene(answer(*GREET, {"action": "delete", "path": "check_base.py"}), rules=[
            {"text": "Name things plainly."}, {"text": "Write no comments.", "scope": "writers"},
            {"text": "Cite every line.", "scope": "advisers"}, {"text": "Use tabs.", "enabled": False}])
        project.git("config", "core.hooksPath", ".githooks")  # relative: every worktree has a folder of its own
        before = project.rev()
        out = self.write_(project, "--file", "price.py")
        tree = project.root / ".worktrees" / "greeting"
        self.assertIn("made the worktree %s" % tree, out)
        self.assertTrue((tree / ".githooks" / "reference-transaction").is_file())  # the door is there too
        [request] = self.provider.requests
        system, user = (message["content"] for message in request["body"]["messages"])
        for part in ("Api writer", "Change as little as you can.", "Name things plainly.", "Write no comments."):
            self.assertIn(part, system)
        for part in ("Cite every line.", "Use tabs."):
            self.assertNotIn(part, system + user)
        for part in ("Add a greeting module.", "def discount(rate):", "check_base.py\n"):
            self.assertIn(part, user)
        self.assertEqual(request["headers"]["Authorization"], "Bearer " + KEY)
        self.assertEqual(project.git("log", "-1", "--format=%s", "greeting"), "Add a greeting module")
        self.assertEqual(project.git("diff", "--name-status", "main", "greeting").split("\n"),
                         ["D\tcheck_base.py", "A\tcheck_greet.py", "A\tgreet.py"])
        self.assertEqual(project.git("status", "--porcelain", "--untracked-files=all", cwd=tree), "")
        self.assertEqual(project.rev(), before)  # veto write moves no main branch
        self.assertEqual(answers(self.merge(project, "greeting").stdout), {"greeting": "in"})
        self.assertEqual(project.git("show", "main:greet.py"), "VALUE = 1")

    def test_the_commit_that_veto_makes_runs_no_hook_of_the_project(self):
        project = self.scene(answer(*GREET))
        marker = self.folder / "hook ran"
        for name in ("post-commit", "prepare-commit-msg", "post-index-change"):
            hook = project.write(".git/hooks/" + name, "#!/bin/sh\necho ran > '%s'\n" % marker.as_posix())
            hook.chmod(0o755)
        self.write_(project)
        self.assertFalse(marker.exists())  # a hook may run a file of the project, which the writer may change

    def test_what_a_writer_may_not_do_and_an_answer_that_is_not_whole_change_nothing(self):
        cases = [
            (answer(*GREET, write(".git", "gitdir: elsewhere\n")), "Git's own folder"),
            (answer(*GREET, write(".git/config")), "Git's own folder"),
            (answer(*GREET, write(".shared_agent/config.toml")), "the folder .shared_agent"),
            (answer(*GREET, write("../outside.py")), 'change 3 has to have a "path" inside the repository'),
            (answer(*GREET, write("/etc/passwd")), 'change 3 has to have a "path" inside the repository'),
            (answer(*GREET, write(".github/workflows/ci.yml")), "the workflows of GitHub"),
            (answer(*GREET, write("orca.yaml")), "the setup of Orca"),
            (answer(*GREET, write(".env", "A=1\n")), "which a writer does not change"),
            (answer(*GREET, write("greet.py")), "it is in the answer twice"),
            (answer(*GREET, write("price.py/x.py")), "price.py is a file, not a folder"),
            (answer(*GREET, {"action": "delete", "path": "no.py"}), "there is no such file"),
            (answer(*GREET, title="Use %s" % PLAIN), "(the API key)"),
            (answer(write("greet.py", "KEY = '%s'\n" % PLAIN)), "(the API key)"),
            (answer(*GREET, title="two\nlines"), "commit_title has to be one line"),
            (answer(*GREET, reason="length"), "the answer was cut off (finish_reason length)"),
            (answer(*GREET, reason="cancelled"), "finish_reason cancelled"),
            (answer(*GREET, reason=None), "there is no finish_reason"),
            ((200, {}, {**completion("{}"), "error": {"message": "overloaded"}}), "the API reported an error"),
            ((200, {}, completion("Sure! Here it is.")), "it is not the JSON object asked for"),
            (answer(write("price.py", FILES["price.py"])), "writer produced no file changes"),
        ]
        project = self.scene(*[reply for reply, _ in cases])
        with mock.patch.dict(os.environ, {VARIABLE: PLAIN}):
            for _, part in cases:
                with self.subTest(part=part):
                    out = self.write_(project, code=2)
                    self.assertIn(part, out)
                    self.assertNotIn(PLAIN, out)
                    tree = project.root / ".worktrees" / "greeting"
                    self.assertEqual(project.git("rev-parse", "greeting"), project.rev())
                    self.assertEqual(project.git("status", "--porcelain", "--untracked-files=all", cwd=tree), "")
                    self.assertFalse((tree / "greet.py").exists())

    def test_safe_mode_the_base_branch_unclean_work_and_keys_stop_it_before_anything_is_sent(self):
        project = self.scene()
        self.assertIn("never works on main", self.write_(project, branch="main", code=2))
        self.assertIn("there is no writer 2", self.write_(project, "--writer", "2", code=2))
        self.assertIn('there is no writer called "other"', self.write_(project, "--writer", "other", code=2))
        for name, part in (("../x", "is not a plain path"), (".git", "Git's own folder"), ("no.py", "no such file")):
            self.assertIn(part, self.write_(project, "--file", name, code=2))
        self.task.write_text("Use %s.\n" % KEY, encoding="utf-8")
        out = self.write_(project, code=2)
        self.assertIn("looks like it holds a key", out)
        self.assertNotIn(KEY, out)
        self.task.write_text("Add it.\n", encoding="utf-8")
        tree = project.root / ".worktrees" / "greeting"  # made for the --file tries
        (tree / "junk.txt").write_text("half done\n", encoding="utf-8")
        self.assertIn("junk.txt", self.write_(project, code=2))
        safe_mode.enter(project.repo(), "merge", ValueError("it broke"))
        self.assertIn("safe mode", self.write_(project, branch="other", code=2))
        self.assertEqual(self.provider.requests, [])
        self.assertNotIn("refs/heads/other", project.git("for-each-ref", "--format=%(refname)"))

    def test_a_command_writer_is_picked_by_name_and_commits_without_the_keys(self):
        script, seen = self.folder / "writer.py", self.folder / "seen"
        script.write_text(COMMAND, encoding="utf-8")
        project = self.shop(writers=[{"api_base": "http://127.0.0.1:1/v1", "model": "m", "api_key_env": VARIABLE},
                                     {"command": helpers.command(sys.executable, "-B", script, seen), "model": "m2",
                                      "name": "Scripted"}],
                            rules=[{"text": "Name things plainly."}])
        out = self.write_(project, "--writer", "Scripted", "--file", "price.py")
        self.assertIn("Writer 2 (Scripted) made 1 new commit on greeting", out)
        got = json.loads(seen.read_text(encoding="utf-8"))
        for part in ("Add a greeting module.", "Name things plainly.", "price.py", "branch greeting"):
            self.assertIn(part, got["stdin"])
        self.assertEqual(got["stdin"], got["prompt"])  # the same in the file that VETO_PROMPT_FILE names
        self.assertEqual((got["model"], got["keys"]), ("m2", []))
        self.assertEqual(answers(self.merge(project, "greeting").stdout), {"greeting": "in"})

    def test_a_tool_is_started_by_orca_and_not_by_veto_write(self):
        project = self.shop()
        self.assertIn("Start it with Orca", self.write_(project, code=2))


# A writer of its own: it notes what it got, without the values of any variables, and commits a change.
COMMAND = r'''
import json, os, subprocess, sys
from pathlib import Path

sys.stdin.reconfigure(encoding="utf-8")
got = {"stdin": sys.stdin.read(), "prompt": Path(os.environ["VETO_PROMPT_FILE"]).read_text(encoding="utf-8"),
       "model": os.environ["VETO_MODEL"], "keys": [name for name in os.environ if name.endswith("_WRITER_KEY")]}
Path(sys.argv[1]).write_text(json.dumps(got), encoding="utf-8")
Path("greet.py").write_text("VALUE = 1\n", encoding="utf-8")
Path("check_greet.py").write_text("import greet\nassert greet.VALUE == 1\n", encoding="utf-8")
subprocess.run(["git", "add", "greet.py", "check_greet.py"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", "Add a greeting"], check=True)
'''


# --- the fast test, documentation only, and what veto release then runs


class Tiers(ShopCase):
    def scene(self, full=(), **settings):
        """A shop whose fast and full test each note the commit they ran on; `full` are more full commands."""
        self.full, self.fast = self.folder / "full runs", self.folder / "fast runs"
        note = "git rev-parse HEAD >> "
        return self.shop(test=[note + helpers.command(self.full), CHECKS, *full],
                         fast_test=[note + helpers.command(self.fast), CHECKS], **settings)

    def ran(self, path):
        return path.read_text(encoding="utf-8").split() if path.exists() else []

    def release(self, project, *args, code=0):
        done = project.veto("release", "v1", "--no-look", *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def test_a_batch_gets_the_fast_test_and_release_the_full_one(self):
        project = self.scene()
        project.work("login", good("login"))
        self.assertIn("Testing login with the fast test", self.merge(project, "login").stdout)
        self.assertEqual((len(self.ran(self.fast)), len(self.ran(self.full))), (1, 0))
        [landed] = entries(project, "in")
        self.assertEqual((landed["test_tier"], landed["test_sig"], landed["tested"]), ("fast", None, True))
        self.assertIn("These were the full tests.", self.release(project))
        self.assertEqual((len(self.ran(self.fast)), len(self.ran(self.full))), (1, 1))
        [preview] = entries(project, "preview")
        self.assertEqual((preview["test_tier"], preview["test_sig"]),
                         ("full", config.test_sig(config.load(project.repo()))))
        self.release(project)  # tested in full now: not again
        self.assertEqual(len(self.ran(self.full)), 1)

    def test_release_fails_where_the_full_test_does(self):
        project = self.scene(full=[helpers.missing("slow.flag")])
        project.work("slow", {"slow.flag": "1\n"})
        self.merge(project, "slow")
        self.assertIn("the tests fail on main", self.release(project, code=2))
        self.assertEqual(entries(project, "preview"), [])

    def test_commands_changed_after_the_list_bring_a_new_list(self):
        project = self.scene()
        project.work("login", good("login"))
        self.merge(project, "login")
        self.release(project)
        was = config.load(project.repo())
        project.configure(setup=was.setup, test=[*was.test, "exit 0"], fast_test=was.fast_test)  # other commands
        out = self.release(project, "--said", "release it", code=2)
        self.assertIn("have changed since the list was shown", out)
        self.assertEqual((len(self.ran(self.full)), entries(project, "release")), (2, []))

    def test_only_documentation_skips_the_tests_and_only_where_the_owner_said_so(self):
        project = self.scene()
        project.work("guide", {"docs/guide.md": "How.\n"})
        self.merge(project, "guide")  # skip_tests_for_docs is off unless it is set
        self.assertEqual(len(self.ran(self.fast)), 1)
        project.configure(test=[CHECKS], fast_test=["git rev-parse HEAD >> " + helpers.command(self.fast), CHECKS],
                          policy={"skip_tests_for_docs": True})
        project.work("notes", {"docs/notes.md": "What.\n", "README.md": "Read me.\n"})
        out = self.merge(project, "notes").stdout
        self.assertIn("Only documentation changed, so no test is run: notes", out)
        self.assertEqual(len(self.ran(self.fast)), 1)
        landed = entries(project, "in")[-1]
        self.assertEqual((landed["tested"], landed["test_tier"], landed["test_sig"]), (True, "docs", None))
        self.assertIsNone(versions.tested_at(project.state().entries(), project.rev()))  # no full test
        # A program under another name, a file that agents act on and a file that runs are no documentation.
        for number, (branch, files) in enumerate((
                ("renamed", {"price.py": None, "docs/price.md": FILES["price.py"]}),
                ("skill", {"skills/x/SKILL.md": "Do it.\n"}), ("prompt", {"prompts/plan.md": "Look.\n"}),
                ("agents", {"AGENTS.md": "Do it.\n"}), ("setting", {"docs/x.json": "{}\n"})), 2):
            with self.subTest(branch=branch):
                project.work(branch, files)
                self.merge(project, branch)
                self.assertEqual(len(self.ran(self.fast)), number)
        tree = project.worktree("runs")
        project.write("docs/run.md", "echo\n", tree)
        (tree / "docs" / "run.md").chmod(0o755)
        project.git("add", "docs/run.md", cwd=tree)
        project.git("update-index", "--chmod=+x", "docs/run.md", cwd=tree)
        project.git("commit", "--quiet", "-m", "runs", cwd=tree)
        self.merge(project, "runs")
        self.assertEqual(len(self.ran(self.fast)), 7)

    def test_the_search_for_the_bad_change_runs_the_tests_also_where_only_documentation_came_before(self):
        project = self.scene(policy={"skip_tests_for_docs": True})
        project.work("guide", {"docs/guide.md": "How.\n"})
        project.work("broken", BROKEN)
        out = self.merge(project, "guide", "broken", code=1).stdout
        self.assertEqual(answers(out), {"guide": "in, passed fast tests (full tests not run on this commit yet)",
                                        "broken": "sent back: tests failed"})
        # The batch, then the part with the documentation alone: which is what came in.
        self.assertEqual((len(self.ran(self.fast)), self.ran(self.fast)[-1]), (2, project.rev()))

    def test_a_cut_after_main_moved_keeps_the_tier(self):
        project = self.scene()
        was = project.rev()
        new = project.work("login", good("login"))
        process = helpers.python(CUT, project.root, was, new)
        code, _, err = helpers.finish(process)
        self.assertEqual((code, project.rev()), (9, new), err)
        done = project.veto("status")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        [landed] = entries(project, "in")
        self.assertEqual((landed["healed"], landed["test_tier"], landed["test_sig"]), (True, "fast", None))
        self.release(project)
        self.assertEqual(len(self.ran(self.full)), 1)


# veto merge lets a batch in and the power goes out before the record says so.
CUT = r'''
import os, sys
from vetolib import door
from vetolib.repo import Repo
from vetolib.state import State

repo, was, new = Repo(sys.argv[1]), sys.argv[2], sys.argv[3]
State.append = lambda self, kind, **fields: os._exit(9)
door.land(repo, State(repo), was, new, ["login"], True, tier="fast", sig=None)
'''


# --- the switches of the owner, and --adviser


class Policy(LookCase):
    def test_a_version_starts_without_a_plan_look_only_where_the_owner_said_so(self):
        orca = FakeOrca(self)
        project = self.scene()
        self.assertIn("nobody has looked at the plan", self.start(project, code=2))
        project.configure(advisers=[{"agent": "codex", "model": "answers"}], test=["exit 0"],
                          policy={"require_plan_look": False})
        plan = project.root / ".shared_agent" / "plans" / "v1.md"
        written = plan.stat().st_mtime
        orca.events(asked("Start v1?"), said("Go", at=int((written - 60) * 1000)))
        out = self.start(project, "--item", "7", code=2)  # an answer given before the plan was written
        self.assertIn("older than the plan", out)
        orca.events(asked("Start v1?"), said("Go", at=int((written + 60) * 1000)))
        self.start(project, "--item", "7")
        [entry] = self.record(project, "start")
        self.assertTrue(entry["no_look"])
        # A look that was asked for is waited for all the same.
        self.write_look(project)
        self.assertIn("not answered", self.start(project, code=2, version="v1"))

    def start(self, project, *args, code=0, version="v1"):
        done = project.veto("start", version, *(args or ("--said", "go")))
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def write_look(self, project):
        name = ".shared_agent/looks/v1/plan-1"
        project.write(name + ".task.md", "what to look at\n")
        part = {"feature": None, "branches": [], "agent": "codex", "model": "answers", "effort": "high",
                "task_file": name + ".task.md", "answer_file": name + ".md", "dispatch": None, "workspace": None}
        project.state().append("look", what="plan", version="v1", main=project.rev(), since=None, parts=[part])

    def test_a_version_is_released_without_a_code_look_only_where_the_owner_said_so(self):
        project = self.scene()
        project.start_version()
        done = project.veto("release", "v1")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        project.configure(advisers=[{"agent": "codex", "model": "answers"}], test=["exit 0"],
                          policy={"require_code_look": False})
        done = project.veto("release", "v1")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("Code look: NOBODY has looked at this code.", done.stdout)
        self.assertIn("Plan look: skipped; nobody looked at the plan.", done.stdout)
        self.look(project, "plan", "v1")
        done = project.veto("release", "v1")
        self.assertIn("Plan look: answered, in .shared_agent/looks/v1/plan-1.md.", done.stdout)

    def test_the_adviser_is_picked_and_told_its_role_and_next_tells_the_next_one_its_own(self):
        rules = [{"text": "Rule for all."}, {"text": "Rule for writers.", "scope": "writers"},
                 {"text": "Rule for advisers.", "scope": "advisers"}]
        rows = [{"agent": "codex", "model": "answers", "name": "First", "role_prompt": "Be the first."},
                {"agent": "claude", "model": "fails", "name": "Second", "role_prompt": "Be the second."},
                {"agent": "codex", "model": "answers", "name": "Third", "role_prompt": "Be the third."}]
        project = self.scene()
        project.configure(advisers=rows, test=["exit 0"], rules=rules)
        out = self.look(project, "plan", "v1", "--adviser", "Nobody", code=2)
        self.assertIn('there is no adviser called "Nobody"', out)
        self.assertIn("leave it out with --next", self.look(project, "plan", "v1", "--adviser", "2", "--next", code=2))
        self.look(project, "plan", "v1", "--adviser", "Second", code=2)  # it fails
        first = self.task(project, "plan-1")
        for part in ("Be the second.", "Rule for all.", "Rule for advisers.", "--- adviser-context "):
            self.assertIn(part, first)
        self.assertNotIn("Rule for writers.", first)
        project.configure(advisers=rows, test=["exit 0"], rules=[{"text": "A new rule."}])
        self.look(project, "plan", "v1", "--next")
        second = self.task(project, "plan-2")
        self.assertIn("Be the third.", second)
        self.assertIn("A new rule.", second)
        for part in ("Be the second.", "Rule for all.", "Rule for advisers."):
            self.assertNotIn(part, second)
        self.assertEqual(second.split("--- adviser-context ")[0], first.split("--- adviser-context ")[0])
        self.assertEqual(second.count("--- adviser-context "), 1)
        self.assertEqual([part["adviser_index"] for look in self.record(project) for part in look["parts"]], [1, 2])
        self.assertEqual([call["model"] for call in self.calls()], ["fails", "answers"])

    def test_a_version_name_of_more_than_120_characters_is_refused(self):
        project = self.scene()
        for args in (("look", "plan", "v" * 121), ("start", "v" * 121, "--said", "go")):
            done = project.veto(*args)
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
            self.assertIn("version name is too long (at most 120 characters)", done.stderr)


if __name__ == "__main__":
    unittest.main()
