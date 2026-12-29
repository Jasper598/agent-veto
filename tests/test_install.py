"""vetolib/install.py through veto.py: what init finds, shows and writes (handbook 4.6)."""

import json
import os
import unittest
from unittest import mock

import helpers
from install_scene import Installing
from stand_ins import only_these_clis, program, script, snapshot
from vetolib import config, door, install


class Init(Installing):
    def test_the_preview_shows_everything_and_writes_nothing(self):
        project = self.scene()
        before = snapshot(project.root)
        out = self.init(project, args=())
        self.assertEqual(snapshot(project.root), before)
        for part in ("main branch: main", "test commands: none", "every entry is recorded as untested",
                     'base = "main"', "[[writers]]", "[[advisers]]", "add the line .shared_agent/",
                     "add the line .worktrees/", "install the hook", "agent-veto.base = main",
                     "Nothing was changed"):
            self.assertIn(part, out)

    def test_yes_locks_the_door_and_writes_the_settings(self):
        project = self.scene()
        out = self.init(project)
        self.assertIn("door: locked", out)
        settings = config.load(project.repo())
        self.assertEqual((settings.base, settings.test, settings.setup, settings.test_minutes),
                         ("main", [], [], 30))
        self.assertEqual([(a.agent, a.model) for a in settings.writers + settings.advisers],
                         [("claude", "claude-sonnet-5-6"), ("codex", "gpt-6.3-astra"),
                          ("claude", "claude-opus-5-6")])
        self.assertEqual(settings.language, "English")
        self.assertIn("the lead changes it to the language the owner speaks",
                      (project.root / config.PATH).read_text(encoding="utf-8"))
        self.assertEqual(self.lines(project)[-2:], [".shared_agent/", ".worktrees/"])
        self.assertEqual(project.git("status", "--porcelain"), "")
        self.assertEqual([(e["kind"], e["main"]) for e in project.state().entries()], [("init", project.rev())])
        project.write("readme.txt", "mine\n")
        refused = project.git("commit", "-a", "-m", "mine", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("veto allow for the owner's own change", refused.stderr)

    def test_a_workspace_opened_after_installing_is_locked_too(self):
        project = self.scene()
        self.init(project)
        self.assertTrue(door.probe(project.repo(), project.worktree("later")))

    def test_a_second_run_adds_nothing_twice_and_keeps_the_record(self):
        project = self.scene()
        self.init(project)
        state = project.root / ".git/agent-veto"
        before = (self.owned(project), (state / "installed.json").read_bytes(), (state / "log.jsonl").read_bytes())
        self.init(project)
        self.assertEqual((self.owned(project), (state / "installed.json").read_bytes(),
                          (state / "log.jsonl").read_bytes()), before)

    def test_settings_that_are_there_are_kept(self):
        project = self.scene()
        project.git("branch", "trunk")
        project.configure(base="trunk", test=["true"])
        mine = (project.root / config.PATH).read_bytes()
        out = self.init(project)
        self.assertIn("kept as they are", out)
        self.assertEqual((project.root / config.PATH).read_bytes(), mine)
        self.assertEqual(project.git("config", "agent-veto.base"), "trunk")

    def test_an_older_hook_of_ours_is_brought_up_to_date(self):
        project = self.scene()
        hook = project.root / ".git/hooks/reference-transaction"
        script(hook, "# agent-veto: an older rule\nexit 0\n")
        self.assertIn("update veto's hook", self.init(project))
        self.assertEqual(hook.read_bytes(), door.HOOK)
        self.assertFalse(hook.with_name("reference-transaction.before-veto").exists())

    def test_a_change_from_outside_is_not_accepted_by_installing_again(self):
        project = self.scene()
        self.init(project)
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "slipped in")
        record = (project.root / ".git/agent-veto/log.jsonl").read_bytes()
        out = self.init(project, code=2)
        self.assertIn("slipped in", out)
        self.assertIn("veto allow", out)
        self.assertEqual((project.root / ".git/agent-veto/log.jsonl").read_bytes(), record)


class Spelling(Installing):
    def test_a_shortened_word_is_not_taken_for_the_whole_one(self):
        project = self.scene()
        before = snapshot(project.root)
        for args in (("init", "--y"), ("uninstall", "--y"), ("ini",), ("allow", "--sai", "go")):
            done = project.veto(*args)
            self.assertEqual(done.returncode, 2, done.stdout)
            self.assertIn("usage:", done.stderr)
        self.assertEqual(snapshot(project.root), before)


class MainBranch(Installing):
    def chosen(self, project):
        self.init(project)
        return project.git("config", "agent-veto.base")

    def test_origin_head_comes_first(self):
        project = self.scene()
        project.git("branch", "develop")
        project.git("update-ref", "refs/remotes/origin/develop", "develop")
        project.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        self.assertEqual(self.chosen(project), "develop")

    def test_master_is_found_while_another_branch_is_checked_out(self):
        project = self.scene()
        project.git("branch", "-m", "main", "master")
        project.git("checkout", "--quiet", "-b", "feature")
        self.assertEqual(self.chosen(project), "master")

    def test_without_those_the_branch_checked_out_now(self):
        project = self.scene()
        project.git("branch", "-m", "main", "trunk")
        self.assertEqual(self.chosen(project), "trunk")

    def test_the_setting_has_to_name_a_branch_exactly(self):
        project = self.scene()
        project.commit({}, "second")
        project.configure(base="main~1")
        before = snapshot(project.root)
        for args in ((), ("--yes",)):
            out = self.init(project, code=2, args=args)
            self.assertIn('config.toml: base is "main~1"', out)
        self.assertEqual(snapshot(project.root), before)

    def test_without_a_commit_it_asks_for_one(self):
        project = self.scene()
        project.git("checkout", "--quiet", "--orphan", "empty")
        project.git("branch", "-D", "main")
        self.assertIn("Make a first commit", self.init(project, code=2))
        self.assertFalse((project.root / ".git/agent-veto").exists())


class Found(Installing):
    REAL = '{"scripts": {"test": "node t.js"}}'

    def test_the_tests_of_the_main_branch_count_not_those_of_a_draft(self):
        project = self.scene({"package.json": self.REAL})
        project.git("checkout", "--quiet", "-b", "draft")
        project.commit({"package.json": None}, "no tests here")
        project.git("worktree", "add", "--quiet", self.folder / "main there", "main")
        self.init(project)
        self.assertEqual(config.load(project.repo()).test, ["npm test"])

    def test_with_main_checked_out_nowhere_it_says_where_it_looked(self):
        project = self.scene({"package.json": self.REAL})
        project.git("checkout", "--quiet", "-b", "draft")
        out = self.init(project, args=())
        self.assertIn("main is not checked out anywhere: looked at the files of draft", out)

    def test_test_commands_of_the_common_kinds(self):
        real = '{"scripts": {"test": "node t.js"}}'
        npm = '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}'
        # This scene's PATH has no Python: on Windows, where a name such as "python3" may only say how to install
        # it, veto then names no test command for pytest.
        pytest = [] if helpers.WINDOWS else ["python3 -m pytest -q"]
        cases = [
            ({"package.json": real}, (["npm install"], ["npm test"])),
            ({"package.json": real, "package-lock.json": "{}"}, (["npm ci"], ["npm test"])),
            ({"package.json": real, "pnpm-lock.yaml": ""},
             (["pnpm install --frozen-lockfile"], ["pnpm test"])),
            ({"package.json": real, "yarn.lock": ""}, (["yarn install --frozen-lockfile"], ["yarn test"])),
            ({"package.json": real, "bun.lock": ""}, (["bun install --frozen-lockfile"], ["bun run test"])),
            ({"package.json": npm, "package-lock.json": "{}"}, ([], [])),
            ({"package.json": "not json"}, ([], [])),
            ({"package.json": '{"scripts": null}'}, ([], [])),
            ({"pytest.ini": ""}, ([], pytest)),
            ({"pyproject.toml": '[project]\ndependencies = ["pytest>=8"]\n'}, ([], pytest)),
            ({"pyproject.toml": "[project]\n"}, ([], [])),
            ({"Cargo.toml": ""}, ([], ["cargo test"])),
            ({"go.mod": ""}, ([], ["go test ./..."])),
            ({"Makefile": "build:\n\ttrue\ntest: build\n\ttrue\n"}, ([], ["make test"])),
            ({"Makefile": "test := 1\ntests:\n\ttrue\n"}, ([], [])),
        ]
        for number, (files, expected) in enumerate(cases):
            with self.subTest(files=files):
                root = self.folder / str(number)
                root.mkdir()
                for name, text in files.items():
                    (root / name).write_text(text, encoding="utf-8")
                self.assertEqual(install._detect_tests(root), expected)

    def test_a_project_that_needs_installing_first_gets_that_as_setup(self):
        project = self.scene({"package.json": '{"scripts": {"test": "node t.js"}}', "pnpm-lock.yaml": "x: 1\n"})
        self.init(project)
        settings = config.load(project.repo())
        self.assertEqual((settings.setup, settings.test), (["pnpm install --frozen-lockfile"], ["pnpm test"]))

    def test_with_one_cli_it_writes_and_advises(self):
        for cli, models in (("claude", ["claude-sonnet-5-6", "claude-opus-5-6"]),
                            ("codex", ["gpt-6.3-astra", "gpt-6.3-astra"])):
            with self.subTest(cli=cli):
                only_these_clis(self, cli)
                project = self.scene()
                self.init(project)
                settings = config.load(project.repo())
                self.assertEqual([(a.agent, a.model) for a in settings.writers + settings.advisers],
                                 [(cli, model) for model in models])

    def test_without_a_cli_nothing_is_done(self):
        only_these_clis(self)
        project = self.scene()
        before = snapshot(project.root)
        self.assertIn("neither the claude nor the codex", self.init(project, code=2))
        self.assertEqual(snapshot(project.root), before)

    def tools(self, **stand_ins):
        """Only these tools are on PATH, each a program that runs this Python code."""
        only_these_clis(self, *stand_ins)
        for name, code in stand_ins.items():
            program(self.folder / ("bin " + " ".join(stand_ins)), name, code)

    def roles(self, project):
        settings = config.load(project.repo())
        return [(a.agent, a.model, a.effort) for a in settings.writers + settings.advisers]

    def test_without_claude_and_codex_opencode_writes_and_advises(self):
        self.tools(opencode='print("opencode/big-pickle\\ndeepseek/deepseek-flash")\n')
        project = self.scene()
        self.assertIn("installed CLIs: opencode", self.init(project))
        self.assertEqual(self.roles(project), [("opencode", "opencode/big-pickle", "")] * 2)

    def test_with_only_a_tool_that_cannot_advise_here_it_says_what_is_missing(self):
        self.tools(agy="")
        project = self.scene()
        before = snapshot(project.root)
        out = self.init(project, code=2)
        for part in ("neither the claude nor the codex", "found: agy", "command or api_base"):
            self.assertIn(part, out)
        self.assertEqual(snapshot(project.root), before)

    def test_settings_with_a_command_or_api_need_no_cli(self):
        only_these_clis(self)
        project = self.scene()
        project.configure(writers=[{"command": "write-it"}],
                          advisers=[{"api_base": "http://localhost:1/v1", "model": "m"}])
        self.assertIn("installed CLIs: none", self.init(project))

    def test_agents_of_orca_are_taken_in_a_repository_that_orca_knows(self):
        only_these_clis(self)
        for agents_of_orca, roles in (
                (("antigravity",), [("antigravity", "gemini-x", "")] * 2),
                (("claude", "antigravity"),
                 [("claude", "claude-sonnet-5-6", "high"), ("claude", "claude-opus-5-6", "high")])):
            with self.subTest(agents=agents_of_orca):
                project = self.scene()
                replies = {"repo list": {"repos": [{"id": "repo-1", "path": str(project.root)}]},
                           "agent installed": {"agents": [{"id": name} for name in agents_of_orca]},
                           "agent models": [{"agent": name, "models": [{"id": "gemini-x"}]}
                                            for name in agents_of_orca]}
                answers = {command: json.dumps({"ok": True, "result": result}) for command, result in replies.items()}
                orca = program(self.folder, "orca", "import sys\n\nanswer = %r.get(' '.join(sys.argv[1:3]))\n"
                               "if answer is None:\n    sys.exit(1)\nprint(answer)\n" % answers)
                with mock.patch.dict(os.environ, ORCA_CLI_COMMAND=str(orca), ORCA_AGENT_SESSION_ID="session-1"):
                    out = self.init(project)
                self.assertIn("agents of Orca: ", out)
                self.assertEqual(self.roles(project), roles)


class TemporaryFiles(Installing):
    def test_what_a_cut_left_goes_with_init_or_uninstall_and_nothing_else_does(self):
        project, linked = self.messy()
        self.init(project)
        folders = (project.root / ".shared_agent", project.root / ".husky/_", linked / ".husky/_",
                   project.root / ".git/info", project.root / ".git")
        for command in (self.init, self.uninstall):
            ours = [folder / ".veto-tmp-0123456789abcdef" for folder in folders]
            theirs = [project.root / ".veto-tmp-in-a-folder-veto-does-not-write",
                      project.root / ".husky/_/.veto-notes", project.root / ".shared_agent/plan.veto-tmp"]
            for path in ours + theirs:
                path.write_text("half", encoding="utf-8")
            command(project)
            self.assertEqual([path for path in ours if path.exists()], [])
            self.assertEqual([path for path in theirs if not path.exists()], [])
            for path in theirs:
                path.unlink()


class OneWorktreeOpen(Installing):
    def test_neither_init_nor_status_calls_the_door_locked(self):
        project = self.scene()
        self.init(project)
        linked = project.worktree("login")
        # The hook is where it belongs; only here it is told to guard another branch.
        project.git("config", "extensions.worktreeConfig", "true")
        project.git("config", "--worktree", "agent-veto.base", "elsewhere", cwd=linked)
        status = project.veto("status")
        self.assertEqual(status.returncode, 2, status.stdout + status.stderr)
        for out in (status.stdout + status.stderr, self.init(project, code=2)):
            self.assertIn("in %s the self-test was not refused" % linked, out)
            self.assertNotIn("door: locked", out)


if __name__ == "__main__":
    unittest.main()
