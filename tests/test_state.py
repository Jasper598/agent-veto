"""vetolib/state.py: the record, approvals, the queue, temporary checkouts and the lock."""

import contextlib
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import helpers
from vetolib import state as state_module
from vetolib.repo import Attention
from vetolib.state import remove_temporary_files

# Each write reads the whole record, so more rounds cost their square: 50 still catch a log without its lock.
ROUNDS = 50

WRITER = """
import sys
from vetolib.repo import Repo
from vetolib.state import State
state = State(Repo(sys.argv[1]))
sys.stdin.read()  # start together
for number in range(int(sys.argv[3])):
    state.append("note", who=sys.argv[2], number=number, padding="x" * 9000)
    state.hand_in("shared", "1" * 40)
    state.hand_in(sys.argv[2] + str(number % 5), "2" * 40)
"""

# Enter a temporary checkout and lose power inside it.
DIES = """
import os, sys
from vetolib.repo import Repo
from vetolib.state import State
repo = Repo(sys.argv[1])
with State(repo).temporary_checkout(repo.rev("HEAD"), sys.argv[2]) as path:
    print(path, flush=True)
    os._exit(9)
"""

# Hold the lock until standard input closes.
HOLDS = """
import sys
from vetolib.repo import Repo
from vetolib.state import State
with State(Repo(sys.argv[1])).lock() as held:
    print(held, flush=True)
    sys.stdin.read()
"""


@contextlib.contextmanager
def clock(seconds):
    """Inside it, state.py works as a new process on a computer whose clock is `seconds` off."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(seconds=seconds)
    with mock.patch.object(state_module, "datetime", Clock), mock.patch.object(state_module, "_latest", ""):
        yield


class Times(helpers.TestCase):
    def test_what_is_written_later_has_a_later_time_although_the_clock_was_set_back(self):
        project = self.project()
        commit = project.work("good", {"a.txt": "a\n"})
        with clock(10):
            first = project.state().hand_in("good", commit)
        with clock(10):
            second = project.state().hand_in("good2", commit)
        with clock(-10):
            third = project.state().hand_in("late", commit)
        self.assertEqual([e["branch"] for e in project.state().waiting()], ["good", "good2", "late"])
        with clock(10):
            back = project.state().append("back", branch="good", commit=commit)
        project.state().drop(first)
        with clock(-10):
            again = project.state().hand_in("good", commit)
        with clock(-20):
            last = project.state().append("note")
        times = [entry["at"] for entry in (first, second, third, back, again, last)]
        self.assertEqual(times, sorted(set(times)))
        # The new draft is not taken for the one that was sent back.
        self.assertEqual([e["branch"] for e in project.state().still_waiting()[0]], ["good2", "late", "good"])

    def test_a_record_from_before_or_with_damage_does_not_stop_it(self):
        state = self.project().state()
        with open(state.dir / "log.jsonl", "ab") as file:  # written when times could go back
            file.write(b'{"kind": "old", "at": "2999-01-01T00:00:00.000000Z"}\n'
                       b'{"kind": "old", "at": "2998-01-01T00:00:00.000000Z"}\n[1]\n{"kind": "old"}\n')
        (state.dir / "queue").mkdir()
        (state.dir / "queue" / "damaged").write_text("{half", encoding="utf-8")
        with mock.patch.object(state_module, "_latest", ""):
            self.assertEqual(state.append("new")["at"], "2999-01-01T00:00:00.000001Z")


class Record(helpers.TestCase):
    def test_four_processes_writing_at_once_break_no_line(self):
        project = self.project()
        writers = [helpers.python(WRITER, project.root, name, ROUNDS) for name in "abcd"]
        for writer in writers:
            writer.stdin.close()
        for code, _, err in map(helpers.finish, writers):
            self.assertEqual(code, 0, err)
        lines = (project.root / ".git/agent-veto/log.jsonl").read_bytes().splitlines()
        notes = [json.loads(line) for line in lines][1:]  # the first is init
        self.assertEqual(sorted((n["who"], n["number"]) for n in notes),
                         [(who, number) for who in "abcd" for number in range(ROUNDS)])
        waiting = project.state().waiting()
        self.assertEqual(sorted(e["branch"] for e in waiting),
                         ["a0", "a1", "a2", "a3", "a4", "b0", "b1", "b2", "b3", "b4",
                          "c0", "c1", "c2", "c3", "c4", "d0", "d1", "d2", "d3", "d4", "shared"])
        self.assertEqual(len(list((project.root / ".git/agent-veto/queue").glob("[!.]*"))), 21)

    def test_half_a_line_from_a_power_cut(self):
        project = self.project()
        state = project.state()
        state.append("one")
        with open(project.root / ".git/agent-veto/log.jsonl", "ab") as file:
            file.write(b'{"kind": "in", "ma')
        self.assertEqual([e["kind"] for e in state.entries()], ["init", "one"])
        state.append("two")
        state.append("three", note="价格")
        entries = project.state().entries()
        self.assertEqual([e["kind"] for e in entries], ["init", "one", "two", "three"])
        self.assertEqual(entries[-1]["note"], "价格")

    def test_times_are_utc_to_the_microsecond_and_sort_as_text(self):
        state = self.project().state()
        times = [state.append("tick")["at"] for _ in range(50)]
        for at in times:
            self.assertRegex(at, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")
        self.assertEqual(times, sorted(times))

    def test_no_record_yet(self):
        state = self.project(door=False).state()
        self.assertEqual((state.entries(), state.waiting(), state.installed()), ([], [], None))
        self.assertIsNone(state.approval("a", "b"))

    def test_approvals_and_what_init_added(self):
        project = self.project()
        state = project.state()
        state.approve("a" * 40, "b" * 40, branches=["login"], tested=True)
        path = project.root / ".git/agent-veto/approvals" / ("a" * 40 + "-" + "b" * 40 + ".json")
        content = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(content, state.approval("a" * 40, "b" * 40))
        self.assertEqual((content["base"], content["commit"], content["branches"], content["tested"]),
                         ("a" * 40, "b" * 40, ["login"], True))
        state.save_installed({"files": ["x"]})
        state.save_installed({"files": ["y"]})
        self.assertEqual(state.installed(), {"files": ["y"]})


class Files(helpers.TestCase):
    def test_only_whole_temporary_names_are_removed(self):
        ours = self.folder / ".veto-tmp-0123456789abcdef"
        theirs = [self.folder / name for name in (
            ".veto-tmp-notes", ".veto-tmp-", ".veto-tmp-0123456789abcde", ".veto-tmp-0123456789abcdef0",
            ".veto-tmp-FEDCBA9876543210", ".veto-tmp-0123456789abcdef.md", "a.veto-tmp-0123456789abcdef")]
        for path in [ours, *theirs]:
            path.write_text("x", encoding="utf-8")
        remove_temporary_files([self.folder, self.folder / "absent"])
        self.assertEqual(sorted(self.folder.iterdir()), sorted(theirs))


class Queue(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.state = self.project().state()

    def waiting(self):
        return [(e["branch"], e["commit"]) for e in self.state.waiting()]

    def test_the_same_draft_keeps_its_place(self):
        first = self.state.hand_in("a", "1")
        self.state.hand_in("b", "1")
        self.assertEqual(self.state.hand_in("a", "1"), first)
        self.assertEqual(self.waiting(), [("a", "1"), ("b", "1")])

    def test_only_the_newest_draft_of_a_branch_and_waiting_changes_nothing(self):
        self.state.hand_in("a", "1")
        self.state.hand_in("b", "1")
        self.state.hand_in("a", "2")
        self.assertEqual(self.waiting(), [("b", "1"), ("a", "2")])
        self.assertEqual(len(list((self.state.dir / "queue").glob("[!.]*"))), 3)

    def test_drop_takes_older_drafts_and_leaves_newer_ones(self):
        self.state.hand_in("a", "1")
        self.state.hand_in("a", "2")
        entry = self.state.waiting()[0]
        self.state.hand_in("b", "1")
        self.state.hand_in("a", "3")
        self.state.drop(entry)
        self.assertEqual(self.waiting(), [("b", "1"), ("a", "3")])
        self.state.drop(self.state.waiting()[1])
        self.assertEqual(self.waiting(), [("b", "1")])
        self.assertEqual(len(list((self.state.dir / "queue").glob("[!.]*"))), 1)

    def test_drop_removes_the_oldest_first_and_the_judged_draft_last(self):
        commits = [str(number) for number in range(10, 22)]
        for commit in commits:
            self.state.hand_in("a", commit)
        entry = self.state.waiting()[0]
        removed, unlink = [], Path.unlink

        def cut(path, *args, **options):
            if len(removed) == len(commits) - 1:  # power goes before the last one
                raise KeyboardInterrupt
            removed.append(path.name.rsplit("-", 1)[1])
            unlink(path, *args, **options)

        with mock.patch.object(Path, "unlink", cut), self.assertRaises(KeyboardInterrupt):
            self.state.drop(entry)
        self.assertEqual(removed, commits[:-1])
        self.assertEqual(self.waiting(), [("a", commits[-1])])

    def test_names_that_look_alike_stay_apart(self):
        names = ["team/fix", "team%2Ffix", "team_fix", "Team/fix", "x" * 200]
        for name in names:
            self.state.hand_in(name, "1")
        self.assertEqual(self.waiting(), [(name, "1") for name in names])
        self.state.drop(self.state.waiting()[0])
        self.assertEqual(self.waiting(), [(name, "1") for name in names[1:]])


class Checkouts(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project()
        self.state = self.project_.state()

    def notes(self):
        folder = self.state.dir / "checkouts"
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []

    def registered(self):
        """Names under <common>/worktrees."""
        folder = self.project_.root / ".git/worktrees"
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []

    def die_inside(self, command):
        code, out, err = helpers.finish(helpers.python(DIES, self.project_.root, command))
        self.assertEqual(code, 9, err)
        return Path(out.strip())

    def test_made_in_the_temporary_folder_and_removed(self):
        with self.state.temporary_checkout(self.project_.rev(), "merge") as path:
            self.assertEqual(path.parent, Path(tempfile.gettempdir()).resolve())
            self.assertEqual((path / "readme.txt").read_text(encoding="utf-8"), "base\n")
            self.assertEqual(self.state.checkout_paths(), [path])
            self.assertEqual(self.registered(), [path.name])
        self.assertFalse(path.exists())
        self.assertEqual((self.notes(), self.registered()), ([], []))

    def test_written_down_before_it_is_made(self):
        # A filter runs while the files are being checked out (hooks are switched off for this).
        seen = self.folder / "seen"
        self.project_.git("config", "filter.peek.smudge",
                          'cat "%s"/agent-veto/checkouts/merge-* > "%s"; cat' % (self.project_.root / ".git", seen))
        self.project_.write(".git/info/attributes", "readme.txt filter=peek\n")
        with self.state.temporary_checkout(self.project_.rev(), "merge") as path:
            self.assertEqual(json.loads(seen.read_text(encoding="utf-8")), {"path": str(path)})

    def test_the_projects_hooks_do_not_run_in_it(self):
        ran = self.folder / "ran"
        for name in ("post-checkout", "post-index-change"):
            self.project_.write(".git/hooks/" + name, '#!/bin/sh\ntouch "%s"\nexit 1\n' % ran.as_posix()).chmod(0o755)
        with self.state.temporary_checkout(self.project_.rev(), "merge") as path:
            self.assertEqual((path / "readme.txt").read_text(encoding="utf-8"), "base\n")
        self.assertFalse(ran.exists())

    def test_ctrl_c_right_after_it_is_written_down_leaves_no_note(self):
        real = state_module._write_json

        def interrupted(path, data):
            real(path, data)
            raise KeyboardInterrupt

        with mock.patch.object(state_module, "_write_json", interrupted):
            with self.assertRaises(KeyboardInterrupt):
                with self.state.temporary_checkout(self.project_.rev(), "merge"):
                    pass
        self.assertEqual((self.notes(), self.registered()), ([], []))

    def test_removed_when_making_or_using_it_fails(self):
        with self.assertRaises(Attention):
            with self.state.temporary_checkout("0" * 40, "merge"):
                pass
        with self.assertRaises(KeyError):
            with self.state.temporary_checkout(self.project_.rev(), "merge") as path:
                (path / "made by a test").write_text("x", encoding="utf-8")
                raise KeyError
        self.assertEqual((self.notes(), self.registered(), path.exists()), ([], [], False))

    def test_complete_although_the_owner_checks_out_only_some_folders(self):
        def command(*options):
            def turn_on(project):
                project.git("sparse-checkout", "init", "--cone", *options)
                project.git("sparse-checkout", "set", "keep")
            return turn_on

        def by_hand(project):  # as older Git did it: one setting for the whole repository
            project.git("config", "core.sparseCheckout", "true")
            project.write(".git/info/sparse-checkout", "/keep/\n/top\n")
            project.git("read-tree", "-mu", "HEAD")

        ways = {"sparse-checkout": command(), "by hand": by_hand}
        if "--[no-]sparse-index" in self.project_.git("sparse-checkout", "init", "-h", check=False).stdout:
            ways["sparse index"] = command("--sparse-index")

        def files(folder):
            return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")
                          if p.is_file() and ".git" not in p.relative_to(folder).parts)

        def settings(project):
            names = ("config", "config.worktree", "info/sparse-checkout")
            return [(project.root / ".git" / n).read_bytes() for n in names if (project.root / ".git" / n).exists()]

        for way, turn_on in ways.items():
            with self.subTest(way):
                project = self.project({"top": "t", "keep/k": "k", "drop/d": "d"})
                project.work("more", {"drop/new": "n", "other/o": "o"})
                turn_on(project)
                before = (files(project.root), settings(project))
                self.assertNotIn("drop/d", before[0])
                repo, state = project.repo(), project.state()
                with state.temporary_checkout(repo.branch_tip("main"), "merge") as path:
                    self.assertEqual(files(path), ["drop/d", "keep/k", "top"])
                    self.assertEqual(repo.combine(path, "more", repo.branch_tip("more")), [])
                    every = ["drop/d", "drop/new", "keep/k", "other/o", "top"]
                    self.assertEqual(files(path), every)
                    project.git("read-tree", "-mu", "HEAD", cwd=path)  # a test may run Git in there
                    self.assertEqual(files(path), every)
                    self.assertEqual(project.git("status", "--porcelain", cwd=path), "")
                self.assertEqual((files(project.root), settings(project)), before)

    def test_the_lock_clears_what_merge_and_allow_left(self):
        left = [self.die_inside(command) for command in ("merge", "allow", "release")]
        self.assertTrue(all(path.exists() for path in left))
        with self.state.lock() as held:
            self.assertTrue(held)
        self.assertEqual([path.exists() for path in left], [False, False, True])
        self.assertEqual(self.registered(), [left[2].name])
        self.assertEqual([re.sub("-.*", "", name) for name in self.notes()], ["release"])

    def test_a_cut_between_writing_down_and_making(self):
        note = self.state.dir / "checkouts" / "merge-dead"
        note.parent.mkdir(parents=True)
        note.write_text(json.dumps({"path": str(helpers.TMP / "veto-dead")}), encoding="utf-8")
        self.state.sweep()
        self.assertEqual(self.notes(), [])

    def test_the_owners_worktrees_survive(self):
        alike = helpers.TMP / "veto-0123456789abcdef"  # looks like ours, but is not on record
        self.project_.git("worktree", "add", "--quiet", "-b", "notes", alike)
        self.project_.write("draft.txt", "not saved yet", cwd=alike)
        away = self.folder / "on a disk"
        self.project_.git("worktree", "add", "--quiet", "-b", "disk", away)
        away.rename(self.folder / "unplugged")
        self.die_inside("merge")
        self.state.sweep()
        with self.state.temporary_checkout(self.project_.rev(), "merge"):
            pass
        (self.folder / "unplugged").rename(away)
        for path in (alike, away):
            self.assertEqual(self.project_.git("status", "--porcelain", cwd=path).replace("?? draft.txt", ""), "")
        self.assertEqual((alike / "draft.txt").read_text(encoding="utf-8"), "not saved yet")


class Lock(helpers.TestCase):
    def test_a_second_one_says_it_waits_or_gives_up_at_once(self):
        project = self.project()
        state = project.state()
        holder = helpers.python(HOLDS, project.root)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline(), "True\n")
        note = state.dir / "checkouts" / "merge-left"
        note.parent.mkdir(exist_ok=True)
        note.write_text(json.dumps({"path": str(helpers.TMP / "veto-left")}), encoding="utf-8")
        with state.lock(wait=False) as held:
            self.assertFalse(held)
        self.assertTrue(note.exists(), "swept without holding the lock")
        waiter = helpers.python(HOLDS, project.root)
        self.assertIn("waiting for another veto", waiter.stderr.readline())
        self.assertEqual(helpers.finish(holder)[0], 0)
        code, out, err = helpers.finish(waiter)
        self.assertEqual((code, out), (0, "True\n"), err)
        with state.lock(wait=False) as held:
            self.assertTrue(held)


if __name__ == "__main__":
    unittest.main()
