"""vetolib/versions.py: what the record and the repository say about versions (handbook 4.3, 4.4)."""

import os
import unittest

import helpers
from vetolib import versions
from vetolib.repo import Attention


def start(version):
    return {"kind": "start", "version": version}


def release(version):
    return {"kind": "release", "version": version}


class Case(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project()
        self.repo = self.project_.repo()

    def write(self, path, content="x\n", age=None):
        """A file under .shared_agent; `age` sets when it was written, in seconds since 1970."""
        target = self.project_.write(".shared_agent/" + path, content)
        if age is not None:
            os.utime(target, (age, age))
        return target


class NamesPlansAndTags(Case):
    def test_what_can_name_a_version(self):
        for name in ("v1", "1.0", "v0.2.0+build_1", "a-b", "V"):
            self.assertEqual(versions.require_name(self.repo, name), name)
        for name in ("", "-x", ".x", "_x", "v 1", "v/1", "v1\n", "v1~1", "v1..2", "v1.lock", "v1.", "é1", "版本1"):
            with self.subTest(name=name):
                self.assertFalse(versions.valid_name(self.repo, name))
                with self.assertRaisesRegex(Attention, "cannot name a version"):
                    versions.require_name(self.repo, name)

    def test_a_plan_has_to_be_there_and_say_something(self):
        self.write("plans/v1.md", "\ufeffAdd login.\n")  # a byte order mark is not part of it
        self.assertEqual(versions.plan(self.repo, "v1"), "Add login.\n")
        for name, content in (("empty", ""), ("blank", "  \n\t\n"), ("latin", b"\xe9\n")):
            self.write("plans/%s.md" % name, content)
        for name, said in (("v2", "there is no plan for v2"), ("empty", "is empty"), ("blank", "is empty"),
                           ("latin", "cannot be read"), ("../v1", "cannot name"),
                           # Too long for a file name: Windows says that there is none of that name.
                           ("v" * 300, "there is no plan" if helpers.WINDOWS else "cannot be read")):
            with self.subTest(name=name), self.assertRaisesRegex(Attention, said):
                versions.plan(self.repo, name)

    def test_the_commit_a_tag_marks(self):
        first = self.project_.rev()
        self.project_.git("tag", "v1")
        self.project_.unguarded("commit", "--quiet", "--allow-empty", "-m", "on")
        self.project_.git("tag", "-a", "-m", "v2", "v2")
        self.assertEqual([versions.tagged(self.repo, name) for name in ("v1", "v2", "v3", "v2~1")],
                         [first, self.project_.rev(), None, None])

    def test_plans_that_were_never_started_nor_tagged_oldest_first(self):
        self.assertEqual(versions.new_plans(self.repo, []), [])  # no folder yet
        for name, age in (("v3", 100), ("v1", 100), ("v2", 50), ("tagged", 1), ("started", 1), ("not a name", 1)):
            self.write("plans/%s.md" % name, age=age)
        self.write("plans/empty.md", " \n")
        self.write("plans/notes.txt")
        self.project_.git("tag", "tagged")
        self.assertEqual(versions.new_plans(self.repo, [start("started")]), ["v2", "v1", "v3"])


class TheRecord(unittest.TestCase):
    def test_the_open_version_is_the_last_one_started_until_it_is_released(self):
        for record, expected in (([], None), ([start("v1")], "v1"), ([start("v1"), release("v1")], None),
                                 ([start("v1"), start("v2")], "v2"), ([start("v1"), release("v0")], "v1"),
                                 ([start("v1"), release("v1"), start("v2")], "v2"),
                                 ([start("v1"), start("v2"), release("v2")], None)):  # v1 was replaced
            with self.subTest(record=record):
                self.assertEqual(versions.open_version(record), expected)
                self.assertEqual(versions.last_start(record), start(expected) if expected else None)

    def test_the_last_list_shown_since_the_start(self):
        def shown(version, main):
            return {"kind": "preview", "version": version, "main": main}

        record = [start("v1"), shown("v1", "a"), shown("v1", "b"), shown("v0", "c")]
        self.assertEqual(versions.last_preview(record), shown("v1", "b"))
        for gone in (record + [start("v1")], record + [release("v1")], [shown("v1", "a")]):
            self.assertIsNone(versions.last_preview(gone))

    def test_when_a_commit_was_first_tested(self):
        record = [{"kind": "in", "main": "a", "tested": False, "at": "t1"},
                  {"kind": "preview", "main": "a", "tested": True, "tested_at": None, "at": "t2"},
                  {"kind": "in", "main": "b", "tested": True, "at": "t3"},
                  {"kind": "preview", "main": "b", "tested": True, "tested_at": "t3", "at": "t4"},
                  {"kind": "preview", "main": "c", "tested": True, "tested_at": "t0", "at": "t5"},
                  {"kind": "preview", "main": "d", "tested": False, "tested_at": None, "at": "t6"}]
        self.assertEqual([versions.tested_at(record, main) for main in "abcde"], ["t2", "t3", "t0", None, None])


class WhatCameIn(Case):
    def veto(self, *args):
        done = self.project_.veto(*args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_release_whose_tag_is_missing(self):
        record = [start("v1"), release("v1")]
        self.assertEqual(versions.pending_release_tag(self.repo, record), release("v1"))
        self.assertIsNone(versions.pending_release_tag(self.repo, record + [start("v2")]))
        self.assertIsNone(versions.pending_release_tag(self.repo, [start("v1")]))
        self.project_.git("tag", "v1")
        self.assertIsNone(versions.pending_release_tag(self.repo, record))

    def test_where_the_last_version_ended(self):
        project = self.project(door=False)
        project.commit({"a.txt": "a\n"}, "second")
        project.lock_door()
        repo, record, installed = project.repo(), project.state().entries(), project.rev()
        self.assertEqual(versions.since(repo, record), (None, installed))  # not the first commit
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "third")
        project.git("tag", "deploy-1")
        project.git("tag", "v1")
        self.assertEqual(versions.since(repo, record), (None, installed))  # no tag has a plan
        project.write(".shared_agent/plans/v1.md", "x\n")
        self.assertEqual(versions.since(repo, record), ("v1", project.rev()))
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "fourth")
        project.git("tag", "-a", "-m", "v2", "v2")
        project.write(".shared_agent/plans/v2.md", "x\n")
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "fifth")
        project.work("side", {"b.txt": "b\n"})
        project.git("tag", "v3", "side")  # not in the main branch
        project.write(".shared_agent/plans/v3.md", "x\n")
        self.assertEqual(versions.since(repo, record), ("v2", project.rev("v2")))
        with self.assertRaisesRegex(Attention, "no record of where main stood"):
            versions.since(self.repo, [])

    def test_the_commits_that_came_in_and_those_that_came_in_untested(self):
        project, record = self.project_, self.project_.state().entries
        project.configure(test=["exit 0"])
        project.start_version()
        begin = project.rev()
        project.work("a", {"a.txt": "a\n"}, "Add a")
        project.work("fix(ui)", {"b.txt": "b\n"}, "Fix the screen")
        self.veto("merge", "a")  # one at a time: the queue is ordered by the clock, which can be set back
        self.veto("merge", "fix(ui)")
        tested = project.rev()
        project.work("note", {"c.txt": "c\n"}, "Fix (typo)")
        self.veto("allow", "note", "--said", "go")
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "tidy up (draft)")
        self.veto("allow", "--outside", "--said", "that one is mine")

        found = versions.came_in(project.repo(), record(), begin, project.rev())
        self.assertEqual([(c["title"], c["branch"]) for c in found],
                         [("Add a", "a"), ("Fix the screen", "fix(ui)"), ("Fix (typo)", "note"),
                          ("tidy up (draft)", None)])  # "draft" is no branch that came in
        self.assertEqual((found[0]["raw_title"], found[-1]["commit"]), ("Add a (a)", project.rev()))
        for since, branches in ((begin, [["note"], []]), (found[-2]["commit"], [[]])):
            self.assertEqual([e["branches"] for e in versions.untested(project.repo(), record(), since)], branches)
        [merged] = [e for e in record() if e["kind"] == "in" and e["main"] == tested]
        self.assertEqual(versions.tested_at(record(), tested), merged["at"])


class Advice(Case):
    def look(self, *names, what="plan", version="v1"):
        parts = [{"task_file": ".shared_agent/looks/v1/%s.task.md" % name,
                  "answer_file": ".shared_agent/looks/v1/%s.md" % name} for name in names]
        return {"kind": "look", "what": what, "version": version, "parts": parts}

    def test_which_parts_are_answered(self):
        look = self.look("code-a-1", "code-b-1", "code-c-1", "code-d-1", what="code")
        self.write("looks/v1/code-a-1.md")
        self.write("looks/v1/code-b-1.md", "  \n")
        self.write("looks/v1/code-c-1.task.md")
        self.write("looks/v1/code-c-1.md.part")
        self.assertEqual(versions.unanswered(self.repo, look), look["parts"][1:])
        for name in (None, ".shared_agent/looks/v1/code-c-1.task.md", ".shared_agent/looks/v1/code-c-1.md.part"):
            self.assertFalse(versions.part_answered(self.repo, {"answer_file": name}), name)
        record = [self.look("plan-1"), look, self.look("code-a-2", what="code", version="v2")]
        self.assertEqual(versions.looks_of(record, "code", "v1"), [look])
        self.assertEqual(versions.last_look(record, "code", "v1"), look)
        self.assertIsNone(versions.last_look(record, "code", "v3"))

    def test_the_numbers_of_the_rounds(self):
        self.assertEqual(versions.look_numbers(self.repo, "v1", "plan"), set())
        for name in ("plan-1.md", "plan-3.task.md", "plan-4.md.part", "plan-picks.md", "code-2.md",
                     "code-login-7.md"):
            self.write("looks/v1/" + name)
        self.assertEqual([versions.look_numbers(self.repo, "v1", name) for name in ("plan", "code", "code-login")],
                         [{1, 3, 4}, {2}, {7}])

    def test_the_latest_round_of_advice_on_a_plan(self):
        def latest(*record):
            found = versions.latest_plan_look(self.repo, list(record), "v1")
            if found is None:
                return None
            self.assertEqual(found.answered, found.mtime is not None)
            return found.number, found.path.name, found.mtime

        self.write("looks/v1/plan-picks.md", age=500)
        self.assertIsNone(latest())
        self.write("looks/v1/plan-1.md", age=100)  # saved by hand
        self.assertEqual(latest(), (1, "plan-1.md", 100))
        self.write("looks/v1/plan-2.task.md", age=200)  # asked again: the first answer does not stand in
        self.assertEqual(latest(), (2, "plan-2.md", None))
        self.write("looks/v1/plan-2.md.part", age=300)
        self.assertEqual(latest(), (2, "plan-2.md", None))
        self.write("looks/v1/plan-2.md", age=400)
        self.assertEqual(latest(), (2, "plan-2.md", 400))
        asked = self.look("plan-3")  # on record, and no file of it yet
        self.assertEqual(latest(asked), (3, "plan-3.md", None))
        self.write("looks/v1/plan-3.md", age=600)
        self.assertEqual(latest(asked), (3, "plan-3.md", 600))
        self.write("looks/v1/plan-4.md", "\n")  # an empty answer is none
        self.assertEqual(latest(asked), (4, "plan-4.md", None))


if __name__ == "__main__":
    unittest.main()
