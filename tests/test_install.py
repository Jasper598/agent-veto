"""vetolib/install.py through veto.py: init and uninstall (handbook 4.6)."""

import os
import shutil
import stat
import unittest

import helpers
from stand_ins import cut_everywhere, only_these_clis, script, snapshot
from vetolib import config, door, install

EARLIER = 'echo "$1" >> "$(git rev-parse --git-common-dir)/earlier-ran"\n'


class Installing(helpers.TestCase):
    def setUp(self):
        super().setUp()
        only_these_clis(self, "claude", "codex")

    def scene(self, files=None):
        return self.project(files, door=False)

    def init(self, project, code=0, args=("--yes",)):
        done = project.veto("init", *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def uninstall(self, project, args=("--yes",)):
        done = project.veto("uninstall", *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def owned(self, project, *more):
        """What has to be the same after uninstalling: the worktrees, the hooks, exclude and config.

        .git itself is left out apart from those, and so is .shared_agent, which stays.
        """
        git = project.root / ".git"
        found = snapshot(project.root, *more, skip=(".git", ".shared_agent"))
        found.update(snapshot(*(git / name for name in ("hooks", "info") if (git / name).exists()),
                              skip=("earlier-ran",)))
        for path in (git / "hooks", git / "info", git / "config"):
            if path.exists():
                found[str(path)] = (path.stat().st_mode, path.read_bytes() if path.is_file() else None)
        return found

    def exclude(self, project):
        return project.root / ".git/info/exclude"

    def lines(self, project):
        return self.exclude(project).read_text().splitlines()

    def round_trip(self, project, *more):
        """Install twice and uninstall: everything is as before."""
        before = self.owned(project, *more)
        self.init(project)
        self.init(project)
        self.uninstall(project)
        self.assertEqual(self.owned(project, *more), before)
        self.assertFalse((project.root / ".git/agent-veto").exists())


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

    def test_without_a_commit_it_asks_for_one(self):
        project = self.scene()
        project.git("checkout", "--quiet", "--orphan", "empty")
        project.git("branch", "-D", "main")
        self.assertIn("Make a first commit", self.init(project, code=2))
        self.assertFalse((project.root / ".git/agent-veto").exists())


class Found(Installing):
    def test_test_commands_of_the_common_kinds(self):
        real = '{"scripts": {"test": "node t.js"}}'
        npm = '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}'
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
            ({"pytest.ini": ""}, ([], ["python3 -m pytest -q"])),
            ({"pyproject.toml": '[project]\ndependencies = ["pytest>=8"]\n'}, ([], ["python3 -m pytest -q"])),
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
                    (root / name).write_text(text)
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


class Hooks(Installing):
    def test_another_hook_of_the_same_name_is_kept_called_first_and_given_back(self):
        project = self.scene()
        hook = project.root / ".git/hooks/reference-transaction"
        script(hook, EARLIER)
        earlier = hook.read_bytes()
        before = self.owned(project)
        self.assertIn("rename the hook", self.init(project, args=()))
        self.init(project)
        self.assertEqual(hook.with_name("reference-transaction.before-veto").read_bytes(), earlier)
        ran = project.root / ".git/earlier-ran"
        ran.unlink(missing_ok=True)
        project.git("branch", "other")
        self.assertIn("prepared", ran.read_text())
        self.init(project)
        self.uninstall(project)
        self.assertEqual(self.owned(project), before)

    def test_it_stops_when_the_other_name_is_taken_too(self):
        project = self.scene()
        hook = project.root / ".git/hooks/reference-transaction"
        script(hook, EARLIER)
        script(hook.with_name("reference-transaction.before-veto"), "exit 0\n")
        before = snapshot(project.root)
        for args in ((), ("--yes",)):
            self.assertIn("is taken too", self.init(project, code=2, args=args))
        self.assertEqual(snapshot(project.root), before)

    def husky(self):
        """master, husky's relative hooks folder with its own hook, and a second worktree."""
        project = self.scene()
        project.git("branch", "-m", "main", "master")
        linked = project.worktree("login", at="master")
        script_at = project.root / ".husky/_/reference-transaction"
        script_at.parent.mkdir(parents=True)
        script(script_at, "exit 0\n")
        (project.root / ".husky/_/.gitignore").write_text("*\n")
        project.git("config", "core.hooksPath", ".husky/_")
        return project, linked

    def test_husky_is_locked_in_every_worktree_and_leaves_no_new_files(self):
        project, linked = self.husky()
        os.unlink(project.root / ".husky/_/.gitignore")  # so that only veto's lines can hide the hooks
        before = self.owned(project, linked)
        self.init(project)
        for root in (project.root, linked):
            self.assertTrue(door.probe(project.repo(), root))
            self.assertEqual(project.git("status", "--porcelain", cwd=root), "")
        for name in ("reference-transaction", "reference-transaction.before-veto"):
            self.assertEqual(self.lines(project).count("/.husky/_/" + name), 1)
        self.uninstall(project)
        self.assertEqual(self.owned(project, linked), before)

    def test_a_worktree_made_after_installing_is_locked_by_the_next_command(self):
        project, _ = self.husky()
        self.init(project)
        later = project.worktree("later", at="master")
        self.assertFalse(door.probe(project.repo(), later))
        project.veto("allow", "--said", "nothing to do")
        self.assertTrue(door.probe(project.repo(), later))
        self.uninstall(project)
        self.assertFalse((later / ".husky/_/reference-transaction").exists())

    def test_a_hooks_folder_outside_the_repository_is_left_to_the_owner(self):
        project = self.scene()
        shared = self.folder / "shared hooks"
        shared.mkdir()
        project.git("config", "core.hooksPath", shared)
        self.assertIn("veto does not write to", self.init(project, args=()))
        out = self.init(project, code=2)
        self.assertIn(str(shared / "reference-transaction"), out)
        self.assertIn(str(door.HOOK_SOURCE), out)
        self.assertEqual(list(shared.iterdir()), [])
        shutil.copy(door.HOOK_SOURCE, shared)
        (shared / "reference-transaction").chmod(0o755)
        self.assertIn("door: locked", self.init(project))
        out = self.uninstall(project)
        self.assertIn("Remove %s yourself" % (shared / "reference-transaction"), out)
        self.assertEqual((shared / "reference-transaction").read_bytes(), door.HOOK)

    def test_a_hooks_folder_under_version_control_is_left_to_the_owner(self):
        project = self.scene({"githooks/reference-transaction": "#!/bin/sh\nexit 0\n"})
        project.git("config", "core.hooksPath", "githooks")
        out = self.init(project, code=2)
        self.assertIn("rename the hook there to reference-transaction.before-veto", out)
        self.assertEqual(project.git("status", "--porcelain"), "")


class Uninstall(Installing):
    def test_the_preview_changes_nothing_and_yes_puts_everything_back(self):
        project = self.scene()
        before = self.owned(project)
        self.init(project)
        installed = snapshot(project.root)
        out = self.uninstall(project, args=())
        self.assertEqual(snapshot(project.root), installed)
        for part in ("remove the hook", "agent-veto.base", ".shared_agent/ .worktrees/", "Nothing was changed"):
            self.assertIn(part, out)
        out = self.uninstall(project)
        self.assertIn(".shared_agent stays", out)
        self.assertEqual(self.owned(project), before)
        self.assertFalse((project.root / ".git/agent-veto").exists())
        self.assertTrue((project.root / config.PATH).exists())

    def test_odd_exclude_and_config_files_come_back_byte_for_byte(self):
        def exclude_without_a_newline(project):
            self.exclude(project).write_bytes(b"# mine\n*.log")

        def exclude_empty(project):
            self.exclude(project).write_bytes(b"")

        def no_exclude(project):
            self.exclude(project).unlink(missing_ok=True)

        def no_info_folder(project):
            shutil.rmtree(project.root / ".git/info", ignore_errors=True)

        def no_hooks_folder(project):
            shutil.rmtree(project.root / ".git/hooks", ignore_errors=True)

        def config_without_a_newline(project):
            path = project.root / ".git/config"
            path.write_bytes(path.read_bytes().rstrip(b"\n"))

        def config_ending_in_a_comment(project):
            with open(project.root / ".git/config", "ab") as file:
                file.write(b"# the owner's note\n")

        for odd in (exclude_without_a_newline, exclude_empty, no_exclude, no_info_folder, no_hooks_folder,
                    config_without_a_newline, config_ending_in_a_comment):
            with self.subTest(odd.__name__):
                project = self.scene()
                odd(project)
                self.round_trip(project)

    def test_what_was_there_before_or_added_later_stays(self):
        project = self.scene()
        self.exclude(project).write_bytes(b".worktrees/\n*.tmp\n")
        project.git("config", "core.autocrlf", "false")
        twin = self.folder / "twin"
        shutil.copytree(project.root, twin)

        def owner_adds(root):
            project.git("config", "core.abbrev", "12", cwd=root)
            project.git("config", "branch.main.description", "mine", cwd=root)
            with open(root / ".git/info/exclude", "a") as file:
                file.write("mine.log\n")

        self.init(project)
        self.assertEqual(self.lines(project), [".worktrees/", "*.tmp", ".shared_agent/"])
        self.init(project)
        owner_adds(project.root)
        owner_adds(twin)
        self.uninstall(project)
        for name in (".git/config", ".git/info/exclude"):
            self.assertEqual((project.root / name).read_bytes(), (twin / name).read_bytes(), name)

    def test_the_owners_own_agent_veto_setting_stays(self):
        project = self.scene()
        self.init(project)
        project.git("config", "agent-veto.trustRemote", "refs/remotes/origin/main")
        self.uninstall(project)
        self.assertEqual(project.git("config", "agent-veto.trustRemote"), "refs/remotes/origin/main")
        self.assertEqual(project.git("config", "--get", "agent-veto.base", check=False).returncode, 1)

    def test_a_door_locked_by_hand_is_taken_over_and_removed(self):
        project = self.scene()
        before = self.owned(project)
        hooks = project.root / ".git/hooks"
        script(hooks / "reference-transaction.before-veto", EARLIER)
        earlier = (hooks / "reference-transaction.before-veto").read_bytes()
        project.lock_door()
        self.init(project)
        self.uninstall(project)
        self.assertEqual((hooks / "reference-transaction").read_bytes(), earlier)
        self.assertTrue(os.stat(hooks / "reference-transaction").st_mode & stat.S_IXUSR)
        (hooks / "reference-transaction").unlink()
        self.assertEqual(self.owned(project), before)

    def test_a_repository_without_veto_says_so_and_stays_as_it_is(self):
        project = self.scene()
        script(project.root / ".git/hooks/reference-transaction.before-veto", "exit 0\n")
        before = snapshot(project.root)
        for args in ((), ("--yes",)):
            self.assertIn("not installed", self.uninstall(project, args=args))
        self.assertEqual(snapshot(project.root), before)

    def test_what_was_handed_in_and_not_let_in_is_named(self):
        project = self.scene()
        self.init(project)
        project.state().hand_in("login", project.work("login", {"login.py": "x\n"}))
        for args in ((), ("--yes",)):
            self.assertRegex(self.uninstall(project, args=args), r"Handed in and not let in.*\n  login at ")


class PowerCut(Installing):
    """The scene with the most to do: a hook to rename, husky, two worktrees, files without a newline."""

    def messy(self):
        project = self.scene()
        linked = project.worktree("login")
        script_at = project.root / ".husky/_/reference-transaction"
        script_at.parent.mkdir(parents=True)
        script(script_at, "exit 0\n")
        (project.root / ".husky/_/.gitignore").write_text("*\n")
        project.git("config", "core.hooksPath", ".husky/_")
        self.exclude(project).write_bytes(b"*.log")
        path = project.root / ".git/config"
        path.write_bytes(path.read_bytes().rstrip(b"\n"))
        return project, linked

    def test_init_cut_anywhere_is_finished_by_running_it_again(self):
        def prepare():
            project, linked = self.messy()
            return project, (linked, self.owned(project, linked))

        def check(project, seen):
            linked, before = seen
            for root in (project.root, linked):
                self.assertTrue(door.probe(project.repo(), root))
            self.assertEqual(sorted(self.lines(project)), sorted(
                ["*.log", ".shared_agent/", ".worktrees/", "/.husky/_/reference-transaction",
                 "/.husky/_/reference-transaction.before-veto"]))
            self.assertEqual([e["kind"] for e in project.state().entries()], ["init"])
            config.load(project.repo())
            self.uninstall(project)
            self.assertEqual(self.owned(project, linked), before)

        cut_everywhere(self, prepare, ["init", "--yes"], check, at_least=7)

    def test_uninstall_cut_anywhere_is_finished_by_running_it_again(self):
        def prepare():
            project, linked = self.messy()
            before = self.owned(project, linked)
            self.init(project)
            return project, (linked, before)

        cut_everywhere(self, prepare, ["uninstall", "--yes"], self.check_gone, at_least=7)

    def check_gone(self, project, seen):
        linked, before = seen
        self.assertEqual(self.owned(project, linked), before)
        self.assertFalse((project.root / ".git/agent-veto").exists())

    def test_init_cut_anywhere_can_be_undone_by_uninstall(self):
        def prepare():
            project, linked = self.messy()
            return project, (linked, self.owned(project, linked))

        cut_everywhere(self, prepare, ["init", "--yes"], self.check_gone, at_least=7,
                       again=["uninstall", "--yes"])

    def test_uninstall_cut_anywhere_can_be_followed_by_init(self):
        def prepare():
            project, linked = self.messy()
            before = self.owned(project, linked)
            self.init(project)
            return project, (linked, before)

        def check(project, seen):
            linked, before = seen
            for root in (project.root, linked):
                self.assertTrue(door.probe(project.repo(), root))
            self.uninstall(project)
            self.check_gone(project, seen)

        cut_everywhere(self, prepare, ["uninstall", "--yes"], check, at_least=7, again=["init", "--yes"])


if __name__ == "__main__":
    unittest.main()
