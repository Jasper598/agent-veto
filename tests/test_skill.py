"""SKILL.md is read in every chat that works with veto: it has to stay short, and what it names has to
be what veto.py takes."""

import argparse
import re
import unittest
from unittest import mock

import helpers
import veto

TEXT = (helpers.SKILL / "SKILL.md").read_bytes()
SPANS = re.findall(r"`([^`\n]+)`", TEXT.decode())  # what is written as code
OTHERS = {"--multi"}  # an option of Orca that stands on its own


def commands():
    """{command: its options}, from the parser of veto.py."""
    with mock.patch.object(argparse.ArgumentParser, "parse_args", lambda parser, *args: parser):
        parser = veto.parse([])
    [choices] = [action.choices for action in parser._actions if isinstance(action, argparse._SubParsersAction)]
    return {name: {option for action in sub._actions for option in action.option_strings} - {"-h", "--help"}
            for name, sub in choices.items()}


class Skill(unittest.TestCase):
    def test_it_is_shorter_than_in_v0_1_0(self):
        self.assertLessEqual(len(TEXT.splitlines()), 130)
        self.assertLessEqual(len(TEXT), 13800)

    def test_it_says_what_differs_on_windows(self):
        [compatibility] = re.findall(r"(?m)^compatibility: (.+)$", TEXT.decode())
        self.assertIn("native Windows", compatibility)
        for said in ("python", "cmd.exe", 'powershell -NoProfile -Command "..."', '"'):
            self.assertIn(said, SPANS)

    def test_the_paths_in_its_commands_are_quoted(self):
        for span in SPANS:
            if " " in span:  # a command; a user folder on Windows often has a space
                with self.subTest(span):
                    self.assertNotRegex(re.sub(r'"[^"]*"', "", span), "<(repository|skill_dir|dir|task)>")

    def test_every_command_and_option_it_names_is_taken_by_veto(self):
        known = commands()
        anywhere = set().union(*known.values())
        for span in SPANS:
            words = span.split()
            options = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", span)) - OTHERS
            if words[0] == "veto" and len(words) > 1:
                with self.subTest(span):
                    self.assertIn(words[1], known)
                    self.assertLessEqual(options, known[words[1]])
                    if words[1] == "look" and len(words) > 2 and words[2][0] not in "<.-":
                        self.assertIn(words[2], ("plan", "code"))
            elif words[0].startswith("--"):
                with self.subTest(span):
                    self.assertLessEqual(options, anywhere)

    def test_every_command_of_veto_is_in_the_table(self):
        rows = [line for line in TEXT.decode().splitlines() if line.startswith("| `veto ")]
        self.assertEqual({name for row in rows for name in re.findall(r"`veto ([a-z]+)", row)}, set(commands()))

    def test_the_variables_it_names_are_those_that_a_command_adviser_gets(self):
        look = (helpers.SKILL / "scripts" / "vetolib" / "look.py").read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r"(?<![A-Z_])VETO_[A-Z_]+", TEXT.decode())),
                         set(re.findall(r"(?<![A-Z_])VETO_[A-Z_]+(?==)", look)))


class Workflow(unittest.TestCase):
    def test_github_runs_the_tests_on_three_systems_with_the_python_of_the_matrix(self):
        text = (helpers.SKILL.parents[1] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("os: [ubuntu-latest, macos-latest, windows-latest]", text)
        self.assertIn("python-version: ['3.11', '3.13']", text)
        self.assertEqual(re.findall(r"(\S+) tests/run\.py(.*)", text),  # the matrix: quick, then all; reftable: all
                         [("python", " --fast"), ("python", ""), ("python", "")])


if __name__ == "__main__":
    unittest.main()
