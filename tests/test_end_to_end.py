"""One story from installing to uninstalling, everything through veto.py."""

import re
import subprocess
import sys
import unittest

import helpers
import merge_helpers
from merge_helpers import BROKEN, CHECKS, answers, good
from stand_ins import only_these_clis, snapshot

SETTINGS = """base = "main"
test = [%s]
test_minutes = 1
language = "English"
[[writers]]
agent = "claude"
model = "some-model"
effort = "high"
[[advisers]]
agent = "claude"
model = "some-model"
effort = "high"
"""


class Story(helpers.TestCase):
    def veto(self, project, *args, code=0):
        done = project.veto(*args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def status(self, project):
        out = self.veto(project, "status")
        self.assertIn("door: locked\n", out)
        return out

    def test_from_installing_to_uninstalling(self):
        only_these_clis(self, "claude")
        project = self.project({**merge_helpers.FILES, "note.txt": "note\n", "settings.txt": "colour = red\n"},
                               door=False)
        git = project.root / ".git"

        def owners_files():
            return snapshot(git / "hooks", git / "info"), (git / "config").read_bytes()

        before = owners_files()

        # --- install, with the project's own tests
        project.write(".shared_agent/config.toml", SETTINGS % ('"%s"' % CHECKS.replace('"', '\\"')))
        self.assertIn("Nothing was changed", self.veto(project, "init"))
        self.assertEqual(owners_files(), before)
        self.assertIn("door: locked", self.veto(project, "init", "--yes"))
        self.assertIn("Nothing is waiting and nothing needs fixing", self.status(project))

        # --- a commit straight on main is refused; the owner's word lets it in
        start = project.rev()
        project.write("note.txt", "the owner's note\n")
        refused = project.git("commit", "--quiet", "-am", "by hand", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("veto allow for the owner's own change", refused.stderr)
        self.assertEqual(project.rev(), start)
        self.veto(project, "allow", "--said", "let my note in")
        self.assertEqual(project.git("show", "main:note.txt"), "the owner's note")
        self.assertIn("last in: the owner's own change", self.status(project))

        # --- the writers' work goes in once a version is open
        project.write(".shared_agent/plans/v1.md", "A shop: search, cart, coupons, stock and a banner.\n")
        self.veto(project, "start", "v1", "--no-look", "--said", "go ahead with v1")

        # --- four writers hand in at the same moment; one of them broke something
        changes = {"search": good("search"), "cart": good("cart"), "coupons": BROKEN, "stock": good("stock")}
        for name, files in changes.items():
            project.work(name, files)
        running = {name: subprocess.Popen(
            [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "merge", name], cwd=project.root,
            text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for name in changes}
        for name, process in running.items():
            out, err = process.communicate(timeout=merge_helpers.WAIT)
            expected = "sent back: tests failed" if name == "coupons" else "in"
            self.assertEqual(answers(out), {name: expected}, out + err)
            self.assertEqual(process.returncode, 0 if expected == "in" else 1, out + err)

        out = self.status(project)
        self.assertIn("waiting to go in: nothing", out)
        self.assertIn("sent back and not fixed (1):\n  coupons at ", out)
        self.assertIn("tests failed", out)
        log = re.search(r"test output: (.*)", out)[1]
        with open(log) as file:
            self.assertIn("broken on purpose", file.read())
        self.assertIn("Give coupons's reason", out)
        self.assertIn("veto merge coupons", out)

        # --- its writer repairs it, in the same workspace
        project.work("coupons", {"check_broken.py": None, **good("coupons")})
        self.assertIn("coupons has changed since it was sent back", self.status(project))
        self.assertEqual(answers(self.veto(project, "merge", "coupons")), {"coupons": "in"})
        self.assertIn("sent back and not fixed: nothing", self.status(project))

        # --- a key is sent back when a writer hands it in, and only mentioned when the owner lets it in
        project.work("payments", {"payments.txt": "key = %s\n" % helpers.FAKE_KEY})
        self.assertIn("payments: sent back: looks like a secret", self.veto(project, "merge", "payments", code=1))
        self.assertIn("payments at ", self.status(project))
        out = self.veto(project, "allow", "payments", "--said", "that key is made up, let it in")
        self.assertIn("veto: warning: payments.txt:1", out)
        self.assertNotIn(helpers.FAKE_KEY, out)
        self.assertIn("sent back and not fixed: nothing", self.status(project))

        # --- somebody merges into main by hand: refused, but Git has put the files there already
        project.write("settings.txt", "colour = blue\n")  # the owner's, not committed
        project.work("banner", {"banner.txt": "sale\n"})
        start = project.rev()
        refused = project.git("merge", "--quiet", "banner", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(project.rev(), start)
        self.assertTrue((project.root / "banner.txt").exists())

        # veto status recognises the leftover and prints what clears it.
        out = self.status(project)
        self.assertIn("holds the files of banner", out)
        command = re.search(r"(?m)^      (git -C .* read-tree -m -u \w+ \w+)$", out)[1]
        cleared = subprocess.run(command, shell=True, cwd=self.folder, text=True, capture_output=True)
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        self.assertFalse((project.root / "banner.txt").exists())
        self.assertEqual((project.root / "settings.txt").read_text(), "colour = blue\n")
        project.work("banner", {"banner.txt": "big sale\n"})  # its writer went on
        self.assertEqual(answers(self.veto(project, "merge", "banner")), {"banner": "in"})
        self.assertEqual((project.root / "banner.txt").read_text(), "big sale\n")
        self.assertEqual((project.root / "settings.txt").read_text(), "colour = blue\n")

        # --- uninstall: the owner's files are as before, byte for byte
        self.assertIn("Nothing was changed", self.veto(project, "uninstall"))
        self.veto(project, "uninstall", "--yes")
        self.assertEqual(owners_files(), before)
        self.assertFalse((git / "agent-veto").exists())
        self.assertEqual(sorted(project.git("status", "--porcelain").splitlines()),
                         [" M settings.txt", "?? .shared_agent/"])


if __name__ == "__main__":
    unittest.main()
