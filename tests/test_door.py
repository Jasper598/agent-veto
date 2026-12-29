"""vetolib/door.py: keeping the hook in place, the self-test, where main stands, letting in."""

import os
import shutil
import time
import unittest
from unittest import mock

import helpers
from vetolib import door
from vetolib.repo import Attention, Unforeseen

# Move main and lose power before anything is recorded.
CUT = """
import os, sys
from vetolib import door
from vetolib.repo import Repo
from vetolib.state import State
repo = Repo(sys.argv[1])
def move(old, new):
    repo.fast_forward(old, new)
    os._exit(9)
door.land(repo, State(repo), sys.argv[2], sys.argv[3], ["login"], True, owner="go", answer="e1", move=move)
"""


class Door(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project()
        self.hook = self.project_.root / ".git/hooks/reference-transaction"

    def check(self):
        return door.check(self.project_.repo(), self.project_.state())

    def test_in_order(self):
        self.assertEqual(self.check(), [])

    def test_restores_a_missing_old_damaged_or_dead_hook(self):
        older = b"#!/bin/sh\n# agent-veto: an older rule\nexit 0\n"
        harms = [self.hook.unlink, lambda: self.hook.write_bytes(older),
                 lambda: self.hook.write_bytes(door.HOOK[:100]),
                 lambda: self.hook.write_bytes(door.HOOK.replace(b"\n", b"\r\n"))]
        if not helpers.WINDOWS:  # Windows keeps no mark that says a file can be run
            harms.append(lambda: self.hook.chmod(0o644))
        for harm in harms:
            harm()
            self.assertEqual(self.check(), [self.hook])
            self.assertEqual(self.hook.read_bytes(), door.HOOK)
            self.assertTrue(os.access(self.hook, os.X_OK))

    def test_somebody_elses_hook_is_left_alone(self):
        self.hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        with self.assertRaisesRegex(Attention, "reference-transaction is a hook that is not veto's"):
            self.check()
        self.assertEqual(self.hook.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")

    def test_a_hooks_folder_outside_the_repository_is_not_written(self):
        outside = self.folder / "shared hooks"
        self.project_.git("config", "core.hooksPath", outside)
        with self.assertRaises(Attention) as caught:
            self.check()
        self.assertIn(str(outside / "reference-transaction"), str(caught.exception))
        self.assertFalse(outside.exists())
        outside.mkdir()  # the owner puts it there: fine, although veto could not have
        (outside / "reference-transaction").write_bytes(door.HOOK)
        (outside / "reference-transaction").chmod(0o755)
        self.assertEqual(self.check(), [])

    def test_hooks_switched_off(self):
        self.project_.git("config", "core.hooksPath", "/dev/null")
        # On Windows Git, and veto with it, takes /dev/null for a folder of that name, outside the repository.
        with self.assertRaisesRegex(Attention, r"[/\\]dev[/\\]null[/\\]reference-transaction is missing"):
            self.check()

    def test_a_hook_under_version_control_is_not_written(self):
        self.project_.git("config", "core.hooksPath", "githooks")
        stale = "#!/bin/sh\n# agent-veto: stale\n"
        self.project_.unguarded("add", "--", self.project_.write("githooks/reference-transaction", stale))
        with self.assertRaisesRegex(Attention, "version control"):
            self.check()
        self.assertEqual((self.project_.root / "githooks/reference-transaction").read_text(encoding="utf-8"), stale)

    def test_a_relative_hooks_folder_is_filled_in_every_worktree(self):
        linked = self.project_.worktree("login")
        away = self.project_.worktree("away")
        away.rename(self.folder / "unplugged")
        self.project_.git("config", "core.hooksPath", ".husky/_")
        repo, state = self.project_.repo(), self.project_.state()
        places = [root / ".husky/_/reference-transaction" for root in (self.project_.root, linked)]
        with state.temporary_checkout(self.project_.rev(), "merge"):
            self.assertEqual(door.hook_places(repo), places)
        self.assertFalse(door.probe(repo, linked))
        self.assertEqual(self.check(), places)
        self.assertTrue(door.probe(repo, linked))
        self.assertFalse(away.exists())

    def two_folders(self):
        """A linked worktree, each with a hooks folder of its own. Returns (repo, state, linked)."""
        linked = self.project_.worktree("login")
        self.project_.git("config", "core.hooksPath", ".husky/_")
        return self.project_.repo(), self.project_.state(), linked

    def test_a_checkout_made_while_the_worktrees_are_listed_is_not_taken_for_a_worktree(self):
        repo, state, linked = self.two_folders()
        listed = repo.worktrees
        other = state.temporary_checkout(self.project_.rev(), "merge")  # of another veto

        def made_first():
            other.__enter__()
            self.addCleanup(other.__exit__, None, None, None)
            return listed()

        repo.worktrees = made_first
        self.assertEqual(door.hook_places(repo),
                         [root / ".husky/_/reference-transaction" for root in (self.project_.root, linked)])

    def test_a_checkout_removed_after_the_worktrees_were_listed_is_skipped(self):
        repo, state, linked = self.two_folders()
        listed = repo.worktrees
        other = state.temporary_checkout(self.project_.rev(), "merge")
        path = other.__enter__()

        def removed_after():
            found = listed()
            other.__exit__(None, None, None)
            self.assertIn(path, [w.path for w in found])
            return found

        repo.worktrees = removed_after
        self.assertEqual(door.hook_places(repo),
                         [root / ".husky/_/reference-transaction" for root in (self.project_.root, linked)])

    def asked_while(self, repo, path, harm):
        """Make `harm` happen just as Git is about to be asked about the worktree at `path`."""
        real = repo.git

        def git(*args, **options):
            if options.get("cwd") == path:
                harm()
            return real(*args, **options)

        repo.git = git

    def test_a_worktree_that_vanishes_as_it_is_asked_about_is_skipped(self):
        # The whole folder, or only its link to the repository: that is where a removal can be.
        for harm in (shutil.rmtree, lambda path: (path / ".git").unlink()):
            with self.subTest(harm=harm):
                self.setUp()
                repo, _, linked = self.two_folders()
                self.asked_while(repo, linked, lambda: harm(linked))
                self.assertEqual(door.hook_places(repo),
                                 [self.project_.root / ".husky/_/reference-transaction"])

    def test_a_failure_in_a_worktree_that_is_still_there_is_not_hidden(self):
        repo, _, linked = self.two_folders()

        def fail():
            raise Attention("something else")

        self.asked_while(repo, linked, fail)
        with self.assertRaisesRegex(Attention, "something else"):
            door.hook_places(repo)

    def test_one_hooks_folder_under_two_names_counts_once(self):
        linked = self.project_.worktree("login")
        self.project_.git("config", "core.hooksPath", "githooks")
        (self.project_.root / "githooks").mkdir()
        helpers.link_folder(self.project_.root / "githooks", linked / "githooks")
        place = self.project_.root / "githooks" / "reference-transaction"
        self.assertEqual(door.hook_places(self.project_.repo()), [place])
        self.assertEqual(self.check(), [place])

    def test_what_may_be_written(self):
        linked = self.project_.worktree("login")
        nested = self.project_.root / ".worktrees" / "inner"
        self.project_.git("worktree", "add", "--quiet", "-b", "inner", nested)
        repo = self.project_.repo()
        for path, fine in ((self.hook, True), (linked / "hooks/x", True), (nested / "new", True),
                           (linked / "readme.txt", False), (nested / "readme.txt", False),
                           (self.folder / "elsewhere/x", False), (linked / ".git", False)):
            self.assertEqual(door.can_write(repo, path), fine, path)
        helpers.link_folder(self.folder, self.project_.root / "link out")
        self.assertFalse(door.can_write(repo, self.project_.root / "link out" / "x"))

    def test_ours_or_not(self):
        self.assertTrue(door.is_ours(self.hook))
        self.hook.write_bytes(b"#!/bin/sh\n# agent-veto: an older rule\n")
        self.assertTrue(door.is_ours(self.hook))
        for other in (b"#!/bin/sh\necho mine\n", b"#!/bin/sh\nexec veto # agent-veto\n",
                      b"", b"#!/bin/sh\n", door.HOOK.split(b"# agent-veto")[0]):
            self.hook.write_bytes(other)
            self.assertFalse(door.is_ours(self.hook), other)
            with self.assertRaisesRegex(Attention, "not veto's"):
                self.check()
            self.assertEqual(self.hook.read_bytes(), other)
        door.install_hook(self.hook)
        self.assertEqual(self.check(), [])
        self.assertFalse(door.is_ours(self.hook.with_name("absent")))

    def test_not_installed(self):
        project = self.project(door=False)
        with self.assertRaisesRegex(Attention, "veto init"):
            door.check(project.repo(), project.state())
        self.assertFalse(door.probe(project.repo()))


class Probe(helpers.TestCase):
    def test_locked_and_open(self):
        project = self.project()
        repo, main = project.repo(), project.rev()
        self.assertTrue(door.probe(repo))
        self.assertTrue(door.probe(repo, project.worktree("login")))
        self.assertEqual(project.rev(), main)
        hook = project.root / ".git/hooks/reference-transaction"
        for other in ("#!/bin/sh\nexit 0\n", '#!/bin/sh\n[ "$1" != prepared ] || { echo no >&2; exit 1; }\n'):
            hook.write_text(other, encoding="utf-8")
            self.assertFalse(door.probe(repo), other)
        hook.unlink()
        self.assertFalse(door.probe(repo))
        self.assertEqual(project.rev(), main)

    def test_always_the_same_three_objects(self):
        project = self.project()

        def objects():
            listed = project.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
            return set(listed.split())

        before = objects()
        door.probe(project.repo())
        first = objects()
        door.probe(project.repo())
        self.assertEqual((len(first - before), objects()), (3, first))

    def test_a_branch_that_is_locked_is_not_taken_for_an_open_door(self):
        project = self.project()
        files = (project.root / ".git/refs/heads").is_dir() and not (project.root / ".git/reftable").is_dir()
        lock = project.root / (".git/refs/heads/main.lock" if files else ".git/reftable/tables.list.lock")
        lock.touch()
        with self.assertRaisesRegex(Attention, "Git cannot lock main"):
            door.probe(project.repo())
        # A move that is under way lets go after a moment.
        real = time.sleep
        with mock.patch.object(door.time, "sleep", lambda pause: lock.unlink() if pause else real(0)):
            self.assertTrue(door.probe(project.repo()))


class Settle(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project()
        self.was = self.project_.rev()
        self.repo, self.state = self.project_.repo(), self.project_.state()

    def settle(self):
        return door.settle(self.repo, self.state)

    def outside(self):
        count = len(self.state.entries())
        with self.assertRaises(door.Outside) as caught:
            self.settle()
        self.assertEqual(len(self.state.entries()), count)
        self.assertIn(self.was, str(caught.exception))
        return caught.exception

    def test_not_moved(self):
        self.assertIsNone(self.settle())

    def test_a_power_cut_after_main_moved_is_recorded(self):
        new = self.project_.work("login", {"a.txt": "a"})
        code, _, err = helpers.finish(helpers.python(CUT, self.project_.root, self.was, new))
        self.assertEqual((code, self.project_.rev()), (9, new), err)
        self.assertEqual([e["kind"] for e in self.state.entries()], ["init"])
        entry = self.settle()
        del entry["at"]
        self.assertEqual(entry, {"kind": "in", "main": new, "branches": ["login"], "tested": True,
                                 "owner": "go", "answer": "e1", "outside": False, "healed": True})
        self.assertIsNone(self.settle())
        self.assertEqual([e["kind"] for e in self.state.entries()], ["init", "in"])

    def test_what_the_trusted_remote_has_is_recorded(self):
        new = self.project_.work("login", {"a.txt": "a"})
        self.project_.git("update-ref", "refs/remotes/origin/main", new)
        self.project_.unguarded("merge", "--quiet", "--ff-only", new)
        self.assertEqual(self.outside().now, new)  # not trusted unless the owner says so
        self.project_.git("config", "agent-veto.trustRemote", "refs/remotes/origin/main")
        entry = self.settle()
        self.assertEqual((entry["main"], entry["tested"], entry["outside"], entry["healed"], entry["branches"]),
                         (new, False, True, True, []))

    def test_commits_from_outside_are_listed(self):
        self.project_.unguarded("commit", "--quiet", "--allow-empty", "-m", "a new price")
        self.project_.unguarded("commit", "--quiet", "--allow-empty", "-m", "and another")
        error = self.outside()
        self.assertEqual((error.was, error.now, error.forward), (self.was, self.project_.rev(), True))
        self.assertEqual([title for _, title in error.commits], ["a new price", "and another"])
        for text in (self.project_.rev(), "a new price", "and another"):
            self.assertIn(text, str(error))

    def test_rewound(self):
        self.project_.unguarded("commit", "--quiet", "--allow-empty", "-m", "second")
        second = self.project_.rev()
        self.state.append("in", main=second)
        self.project_.unguarded("reset", "--quiet", "--hard", self.was)
        with self.assertRaises(door.Outside) as caught:
            self.settle()
        self.assertEqual((caught.exception.was, caught.exception.now, caught.exception.forward),
                         (second, self.was, False))
        self.assertIn("second", str(caught.exception))

    def test_rewritten(self):
        self.project_.unguarded("commit", "--quiet", "--amend", "-m", "another history")
        error = self.outside()
        self.assertEqual((error.forward, [title for _, title in error.commits]), (False, ["another history"]))

    def test_symbolic_ref(self):
        self.project_.git("branch", "other")
        self.project_.unguarded("symbolic-ref", "refs/heads/main", "refs/heads/other")  # 2.46+ asks the hook
        error = self.outside()  # it reads the same commit, and is still not main any more
        self.assertFalse(error.forward)
        self.assertIn("symbolic ref to refs/heads/other", str(error))

    def test_gone(self):
        self.project_.unguarded("update-ref", "-d", "refs/heads/main")
        error = self.outside()
        self.assertEqual((error.now, error.forward), (None, False))

    def test_no_record(self):
        (self.state.dir / "log.jsonl").unlink()
        with self.assertRaisesRegex(Attention, "veto init"):
            self.settle()


class Land(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project()
        self.was = self.project_.rev()
        self.new = self.project_.work("login", {"a.txt": "a"})
        self.repo, self.state = self.project_.repo(), self.project_.state()

    def test_the_door_is_shut_without_it(self):
        done = self.project_.git("merge", "--quiet", "--ff-only", self.new, check=False)
        self.assertIn("agent-veto: no approval", done.stderr)
        self.assertEqual(self.project_.rev(), self.was)

    def test_approves_moves_and_records(self):
        entry = door.land(self.repo, self.state, self.was, self.new, ["login"], False, owner="yes", answer="e2")
        self.assertEqual(self.project_.rev(), self.new)
        self.assertEqual(self.state.entries()[-1], entry)
        approval = self.state.approval(self.was, self.new)
        for record in (entry, approval):
            self.assertEqual([record[k] for k in ("branches", "tested", "owner", "answer", "outside")],
                             [["login"], False, "yes", "e2", False])
        self.assertEqual((entry["kind"], entry["main"], entry["healed"]), ("in", self.new, False))
        self.assertIsNone(door.settle(self.repo, self.state))

    def test_nothing_is_recorded_when_git_refuses(self):
        self.project_.write("a.txt", "mine")
        with self.assertRaises(Attention):
            door.land(self.repo, self.state, self.was, self.new, ["login"], True)
        self.assertEqual((self.project_.rev(), self.state.entries()[-1]["kind"]), (self.was, "init"))

    def test_a_move_that_git_only_said_it_made(self):
        with self.assertRaises(Unforeseen) as caught:
            door.land(self.repo, self.state, self.was, self.new, ["login"], True, move=lambda old, new: None)
        self.assertNotIsInstance(caught.exception, Attention)
        self.assertIn(self.new, str(caught.exception))
        self.assertEqual((self.project_.rev(), self.state.entries()[-1]["kind"]), (self.was, "init"))

    def test_a_move_that_was_made_and_then_overtaken_is_recorded(self):
        def move(old, new):
            self.repo.fast_forward(old, new)
            self.project_.unguarded("commit", "--quiet", "--allow-empty", "-m", "slipped in")

        entry = door.land(self.repo, self.state, self.was, self.new, ["login"], True, move=move)
        self.assertEqual((entry["kind"], entry["main"], self.state.entries()[-1]), ("in", self.new, entry))
        with self.assertRaises(door.Outside) as caught:
            door.settle(self.repo, self.state)
        self.assertEqual((caught.exception.was, [title for _, title in caught.exception.commits]),
                         (self.new, ["slipped in"]))

    def test_another_way_to_move(self):
        def move(old, new):
            self.repo.git("update-ref", "refs/heads/main", new, old)

        self.project_.write("a.txt", "a")  # fast_forward would refuse over this
        door.land(self.repo, self.state, self.was, self.new, [], False, owner="mine", move=move)
        self.assertEqual(self.project_.rev(), self.new)

    def test_claiming_what_is_already_there(self):
        self.project_.unguarded("merge", "--quiet", "--ff-only", self.new)
        entry = door.land(self.repo, self.state, self.was, self.new, [], False, owner="that was me",
                          outside=True, move=lambda old, new: None)
        self.assertTrue(entry["outside"])
        self.assertIsNone(door.settle(self.repo, self.state))


if __name__ == "__main__":
    unittest.main()
