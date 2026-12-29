"""Stories told through veto.py: from installing to uninstalling, and from a new installation to the tag
of a version."""

import json
import re
import subprocess
import sys
import unittest

import helpers
import look_scene
import merge_helpers
from merge_helpers import BROKEN, CHECKS, answers, good, waiting
from stand_ins import only_these_clis, snapshot
from vetolib import osutil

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


class Commands:
    """veto as a lead runs it, and as it reads what veto says."""

    def veto(self, project, *args, code=0):
        done = project.veto(*args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def status(self, project):
        out = self.veto(project, "status")
        self.assertIn("door: locked\n", out)
        return out

    def next_step(self, project):
        return self.status(project).split("\nnext:\n")[1]


class Story(Commands, helpers.TestCase):
    def test_from_installing_to_uninstalling(self):
        only_these_clis(self, "claude")
        project = self.project({**merge_helpers.FILES, "note.txt": "note\n", "settings.txt": "colour = red\n"},
                               door=False)
        git = project.root / ".git"

        def owners_files():
            return snapshot(git / "hooks", git / "info"), (git / "config").read_bytes()

        before = owners_files()

        # --- install, with the project's own tests
        project.write(".shared_agent/config.toml", SETTINGS % json.dumps(CHECKS))
        self.assertIn("Nothing was changed", self.veto(project, "init"))
        self.assertEqual(owners_files(), before)
        self.assertIn("door: locked", self.veto(project, "init", "--yes"))
        self.assertIn("Write the plan of the next version", self.status(project))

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
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE)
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
        with open(log, encoding="utf-8", errors="replace") as file:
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
        cleared = subprocess.run(command, shell=True, cwd=self.folder, encoding="utf-8", errors="replace",
                                 capture_output=True)
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        self.assertFalse((project.root / "banner.txt").exists())
        self.assertEqual((project.root / "settings.txt").read_text(encoding="utf-8"), "colour = blue\n")
        project.work("banner", {"banner.txt": "big sale\n"})  # its writer went on
        self.assertEqual(answers(self.veto(project, "merge", "banner")), {"banner": "in"})
        self.assertEqual((project.root / "banner.txt").read_text(encoding="utf-8"), "big sale\n")
        self.assertEqual((project.root / "settings.txt").read_text(encoding="utf-8"), "colour = blue\n")

        # --- uninstall: the owner's files are as before, byte for byte
        self.assertIn("Nothing was changed", self.veto(project, "uninstall"))
        self.veto(project, "uninstall", "--yes")
        self.assertEqual(owners_files(), before)
        self.assertFalse((git / "agent-veto").exists())
        self.assertEqual(sorted(project.git("status", "--porcelain").splitlines()),
                         [" M settings.txt", "?? .shared_agent/"])


class VersionStory(Commands, look_scene.LookCase):
    """v0.2.0: at every step the lead does what veto status says is next. codex is a stand-in and Orca is
    not there, so no model is called."""

    def test_from_a_new_installation_to_the_tag_of_a_version(self):
        project = self.project({**merge_helpers.FILES, "note.txt": "note\n"}, door=False)
        tested = self.folder / "tested commits"
        project.configure(setup=["git rev-parse HEAD >> " + helpers.command(tested)], test=[CHECKS],
                          advisers=[{"agent": "codex", "model": "answers", "effort": "high"}])

        def runs():
            return len(tested.read_text(encoding="utf-8").split()) if tested.exists() else 0

        self.assertIn("door: locked", self.veto(project, "init", "--yes"))

        # --- the plan of the version, and a look at it
        self.assertIn("Write the plan of the next version: .shared_agent/plans/<version>.md", self.next_step(project))
        project.write(".shared_agent/plans/v1.0.0.md", "A shop: search and a cart.\n")
        self.assertIn("Run veto look plan v1.0.0.", self.next_step(project))
        self.veto(project, "look", "plan", "v1.0.0")

        # --- the owner hears the points and agrees; before that, nothing goes in
        steps = self.next_step(project)
        self.assertIn("advice on the plan of v1.0.0", steps)
        self.assertIn("(.shared_agent/looks/v1.0.0/plan-1.md)", steps)
        self.assertIn("veto start v1.0.0 --item <n>", steps)
        project.work("search", good("search"), "Add search")
        self.assertIn("no version is open", self.veto(project, "merge", "search", code=2))
        self.assertEqual(waiting(project), [])
        self.veto(project, "start", "v1.0.0", "--said", "Go ahead")

        # --- two writers' work goes in
        steps = self.next_step(project)
        self.assertIn("veto merge <branch>", steps)
        self.assertIn("veto look code v1.0.0", steps)
        project.work("cart", good("cart"), "Add cart")
        out = self.veto(project, "merge", "search", "cart")
        self.assertEqual(answers(out), {"search": "in", "cart": "in"})

        # --- a look at the code, one feature at a time
        self.veto(project, "look", "code", "v1.0.0", "--feature", "search=search", "--feature", "cart=cart")
        self.assertEqual([(call["cli"], call["model"]) for call in self.calls()],
                         [("codex", "answers")] * 3)  # one for the plan, one for each feature

        # --- the owner hears the points; then they let in a change of their own, which no test has run on
        out = self.status(project)
        for feature in ("search", "cart"):
            self.assertRegex(out, r"  %s: answered in \.shared_agent/looks/v1\.0\.0/\S+\.md\n" % feature)
        self.assertIn("After that: veto release v1.0.0", out)
        project.write("note.txt", "my tweak\n")
        self.veto(project, "allow", "--said", "My tweak")

        # --- the list of what goes into the version: main is tested once, because of that change
        self.assertEqual(runs(), 1)  # the batch of the two branches
        shown = self.veto(project, "release", "v1.0.0")
        self.assertEqual(runs(), 2)
        self.assertIn("Release preview of v1.0.0: main is at %s." % project.rev()[:12], shown)
        self.assertIn('the owner\'s own change: the owner said "My tweak"', shown)
        steps = self.next_step(project)
        self.assertIn("veto release v1.0.0 --item <n> (or --said %s)" % osutil.in_quotes("<their exact words>"), steps)
        self.assertIn('the owner\'s own change: the owner said "My tweak"', steps)  # the list, once more

        # --- the owner agrees: the release goes on record and the tag holds the titles of what came in
        self.veto(project, "release", "v1.0.0", "--said", "Ship v1.0.0")
        self.assertEqual(runs(), 2)  # main was tested for the list already
        self.assertEqual(project.git("cat-file", "-t", "refs/tags/v1.0.0"), "tag")
        self.assertEqual(project.rev("refs/tags/v1.0.0"), project.rev())
        self.assertEqual(project.git("for-each-ref", "--format=%(contents)", "refs/tags/v1.0.0").splitlines(),
                         ["Add search", "Add cart", "Owner's own change: note.txt"])

        # --- the version is closed: nothing goes in until the next plan has its yes
        project.work("banner", {"banner.txt": "sale\n"}, "Add banner")
        self.assertIn("no version is open", self.veto(project, "merge", "banner", code=2))
        self.assertEqual(waiting(project), [])
        self.assertIn("Write the plan of the next version", self.next_step(project))
        self.assertEqual([entry["kind"] for entry in project.state().entries()],
                         ["init", "look", "start", "in", "look", "in", "preview", "release"])
        self.assertEqual(self.orca_calls(), [])
        self.assert_no_clone()


if __name__ == "__main__":
    unittest.main()
