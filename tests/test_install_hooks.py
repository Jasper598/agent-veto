"""veto init and the places a hook goes: another hook, husky, folders veto may not write."""

import os
import shutil
import subprocess
import sys
import unittest

import helpers
from install_scene import EARLIER, Installing
from stand_ins import script, snapshot
from vetolib import door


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
        self.assertIn("prepared", ran.read_text(encoding="utf-8"))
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

    def test_a_file_under_the_other_name_that_is_not_on_record_stops_it(self):
        project = self.scene()
        stray = project.root / ".git/hooks/reference-transaction.before-veto"
        script(stray, EARLIER)
        before = snapshot(project.root)
        for args in ((), ("--yes",)):
            self.assertIn("did not put it there", self.init(project, code=2, args=args))
        self.assertEqual(snapshot(project.root), before)  # it was not run either

    def test_two_installations_waiting_in_line_keep_the_earlier_hook(self):
        project = self.scene()
        hook = project.root / ".git/hooks/reference-transaction"
        script(hook, EARLIER)
        earlier = hook.read_bytes()
        holder = helpers.python("import sys\nfrom vetolib.repo import Repo\nfrom vetolib.state import State\n"
                                "with State(Repo(sys.argv[1])).lock():\n    print(flush=True)\n    sys.stdin.read()\n",
                                project.root)
        holder.stdout.readline()
        waiting = [subprocess.Popen([sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "init", "--yes"],
                                    cwd=project.root, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) for _ in range(2)]
        for process in waiting:
            self.assertIn("waiting for another veto command", process.stderr.readline())  # it has planned
        helpers.finish(holder)
        for process in waiting:
            _, error = process.communicate(timeout=60)
            self.assertEqual(process.returncode, 0, error)
        self.assertEqual(hook.with_name("reference-transaction.before-veto").read_bytes(), earlier)
        self.uninstall(project)
        self.assertEqual(hook.read_bytes(), earlier)

    def husky(self):
        """master, husky's relative hooks folder with its own hook, and a second worktree."""
        project = self.scene()
        project.git("branch", "-m", "main", "master")
        linked = project.worktree("login", at="master")
        script_at = project.root / ".husky/_/reference-transaction"
        script_at.parent.mkdir(parents=True)
        script(script_at, "exit 0\n")
        (project.root / ".husky/_/.gitignore").write_text("*\n", encoding="utf-8")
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


if __name__ == "__main__":
    unittest.main()
