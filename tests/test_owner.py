"""vetolib/owner.py: the owner's answer, from a fake `orca` or from --said (handbook 4.4)."""

import os
import unittest
from argparse import Namespace
from unittest import mock

import helpers
from stand_ins import FakeOrca, asked, said
from vetolib import owner
from vetolib.repo import Attention


class Said(helpers.TestCase):
    def test_the_words_are_kept_exactly_and_have_no_number(self):
        words = "  行，放进去吧\nand the tests too  "
        self.assertEqual(owner.read(Namespace(said=words, item=None), self.folder), (words, None, (), None))

    def test_empty_words_are_refused(self):
        for words in ("", "  \n"):
            with self.assertRaisesRegex(Attention, "--said is empty"):
                owner.read(Namespace(said=words, item=None), self.folder)


class Item(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.orca = FakeOrca(self)

    def read(self, item="7"):
        return owner.read(Namespace(said=None, item=item), self.folder)

    def test_the_newest_answer_the_owner_wrote_and_its_question(self):
        self.orca.events(asked("Let login in?"), said("No", "e2", at=2), said("Go ahead", "e3", at=3),
                         said("agent says yes", "e4", actor="agent", at=4),
                         said("status of the owner", "e5", kind="status", at=5),
                         {"id": "e6", "kind": "closed", "actor": {"kind": "owner"}, "data": {}, "at": 6})
        self.assertEqual(self.read(), ("Go ahead", "7:e3", ("Let login in?",), 0.003))
        self.assertEqual(self.orca.calls(), ["bot item show 7 --json"])

    def test_an_answer_to_an_earlier_question_does_not_stand_in_for_the_latest_one(self):
        first = [asked("Let login in?"), said("Go ahead", "e2", answers="e1", at=2)]
        second = dict(asked("Let search in?", event="e3"), at=3)
        self.orca.events(*first, second)
        with self.assertRaisesRegex(Attention, "has not answered the latest question on item 7"):
            self.read()
        self.orca.events(*first, second, said("Yes, login", "e4", answers="e1", at=4))
        with self.assertRaisesRegex(Attention, "has not answered the latest question"):
            self.read()
        self.orca.events(*first, second, said("Yes, search too", "e4", answers="e3", at=4))
        self.assertEqual(self.read(), ("Yes, search too", "7:e4", ("Let search in?",), 0.004))
        self.orca.events(*first, second, said("search is fine", "e5", answers=None, at=5))
        self.assertEqual(self.read().words, "search is fine")

    def test_an_item_number_is_read_as_a_number(self):
        self.orca.events(said("yes", answers=None))
        self.assertEqual([self.read(item).id for item in ("07", "#007", "7")], ["7:e2"] * 3)
        self.assertEqual(self.orca.calls(), ["bot item show 7 --json"] * 3)

    def test_a_comment_of_the_owners_own_has_no_question(self):
        self.orca.events(asked("Let login in?"), said("Merge my change", answers=None))
        self.assertEqual(self.read("#7"), ("Merge my change", "7:e2", (), 0.002))

    def test_the_time_is_that_of_the_event_in_seconds(self):
        self.orca.events(said("yes", answers=None, at=1766000000123))
        self.assertEqual(self.read().at, 1766000000.123)

    def test_no_answer_yet(self):
        self.orca.events(asked("Let login in?"), said("I would", actor="agent"))
        with self.assertRaisesRegex(Attention, "has not answered on item 7 yet.*--said"):
            self.read()

    def test_no_such_item(self):
        self.orca.reply({"ok": False, "error": {"code": "not_found", "message": "no item"}}, code=1)
        with self.assertRaisesRegex(Attention, "there is no Orca item 7"):
            self.read()

    def test_another_error_is_passed_on(self):
        self.orca.reply({"ok": False, "error": {"code": "offline", "message": "Orca is not running"}}, code=1)
        with self.assertRaisesRegex(Attention, "Orca is not running.*--said"):
            self.read()

    def test_an_answer_that_cannot_be_read(self):
        for reply in ("boom", "", '{"ok": true}', "[1]"):
            with self.subTest(reply=reply):
                self.orca.reply(reply, code=1)
                with self.assertRaisesRegex(Attention, "cannot read what Orca said.*--said"):
                    self.read()

    def test_without_orca(self):
        with mock.patch.dict(os.environ, ORCA_CLI_COMMAND=str(self.folder / "absent")):
            with self.assertRaisesRegex(Attention, "Orca could not be asked.*--said"):
                self.read()

    def test_without_the_variable_it_is_orca_on_the_path(self):
        self.orca.events(said("yes", answers=None))
        os.environ.pop("ORCA_CLI_COMMAND")  # FakeOrca's patch puts the environment back
        with mock.patch.dict(os.environ, PATH="%s%s%s" % (self.orca.folder, os.pathsep, os.environ["PATH"])):
            self.assertEqual(self.read().words, "yes")


class After(unittest.TestCase):
    def test_an_answer_has_to_be_later_than_what_the_owner_is_to_see(self):
        owner.require_after(owner.Answer("yes", "7:e2", (), 100.5), 100.0, "the list")
        owner.require_after(owner.Answer("yes", None), 100.0, "the list")  # --said has no time
        for at in (100.0, 99.0):
            with self.assertRaisesRegex(Attention, "7:e2 is older than the list: the owner had not seen it"):
                owner.require_after(owner.Answer("yes", "7:e2", (), at), 100.0, "the list")


class Once(helpers.TestCase):
    def test_an_answer_on_record_is_used_up(self):
        state = self.project().state()
        answer = owner.Answer("yes", "7:e2")
        owner.require_unused(state, answer)
        state.append("start", version="v1", owner="yes", answer="7:e2", no_look=False)
        with self.assertRaisesRegex(Attention, "7:e2 was already used"):
            owner.require_unused(state, answer)
        owner.require_unused(state, owner.Answer("yes", None))


class ThroughVeto(helpers.TestCase):
    def test_the_words_and_the_question_are_shown_and_recorded(self):
        project = self.project()
        project.configure()
        FakeOrca(self).events(asked("Let in your edit of readme.txt?"), said("Go ahead"))
        project.write("readme.txt", "mine\n")
        done = project.veto("allow", "--item", "7")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("The owner's words: Go ahead", done.stdout)
        self.assertIn("answering the question: Let in your edit of readme.txt?", done.stdout)
        entry = project.state().entries()[-1]
        self.assertEqual((entry["owner"], entry["answer"]), ("Go ahead", "7:e2"))

    def test_without_an_answer_nothing_moves(self):
        project = self.project()
        project.configure()
        orca = FakeOrca(self)
        orca.events(asked("Let in your edit?"))
        project.write("readme.txt", "mine\n")
        before = project.rev()
        done = project.veto("allow", "--item", "7")
        self.assertEqual(done.returncode, 2)
        self.assertIn("has not answered", done.stderr)
        self.assertEqual((project.rev(), project.git("diff", "--name-only")), (before, "readme.txt"))


if __name__ == "__main__":
    unittest.main()
