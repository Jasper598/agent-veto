"""veto uninstall: everything back byte for byte, and nothing of the owner's removed."""

import shutil
import unittest

from install_scene import EARLIER, Installing
from stand_ins import script, snapshot
from vetolib import config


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
            with open(root / ".git/info/exclude", "a", encoding="utf-8") as file:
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
        project.lock_door()
        self.init(project)
        self.uninstall(project)
        self.assertEqual(self.owned(project), before)

    def test_a_file_that_veto_did_not_save_is_not_put_back_as_the_hook(self):
        project = self.scene()
        project.lock_door()
        stray = project.root / ".git/hooks/reference-transaction.before-veto"
        script(stray, EARLIER)
        out = self.uninstall(project)
        self.assertIn("veto did not save it", out)
        self.assertFalse(stray.with_name("reference-transaction").exists())
        self.assertTrue(stray.exists())

    def test_a_setting_that_cannot_be_removed_is_said_and_the_record_kept(self):
        project = self.scene()
        project.git("config", "agent-veto.trustRemote", "refs/remotes/origin/main")
        self.init(project)
        busy = project.root / ".git/config.lock"
        busy.write_bytes(b"")
        done = project.veto("uninstall", "--yes")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("agent-veto.base could not be removed", done.stderr)
        self.assertEqual(project.git("config", "agent-veto.base"), "main")
        self.assertTrue((project.root / ".git/agent-veto/installed.json").exists())
        busy.unlink()
        self.uninstall(project)
        self.assertFalse((project.root / ".git/agent-veto").exists())

    def test_commits_that_did_not_come_through_the_door_are_named(self):
        project = self.scene()
        self.init(project)
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "slipped in")
        for args in ((), ("--yes",)):
            out = self.uninstall(project, args=args)
            self.assertRegex(out, "did not go through the door.*\n  \\w+ slipped in")
        self.assertFalse((project.root / ".git/agent-veto").exists())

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


if __name__ == "__main__":
    unittest.main()
