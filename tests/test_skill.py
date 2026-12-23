"""SKILL.md and the prompts it says to send: they have to fit each other."""

import re
import unittest

import helpers

PLACEHOLDER = r"\{[a-z_]+\}"


class Prompts(unittest.TestCase):
    def test_the_skill_says_what_goes_into_every_blank_of_the_two_prompts(self):
        lines = (helpers.SKILL / "SKILL.md").read_text().splitlines()
        rows = [line.lstrip() for line in lines if line.lstrip().startswith("| `{")]
        told = set(re.findall(PLACEHOLDER, "\n".join(line.split("|")[1] for line in rows)))
        blanks = set()
        for name in ("plan.md", "code.md"):
            blanks |= set(re.findall(PLACEHOLDER, (helpers.SKILL / "prompts" / name).read_text()))
        self.assertTrue(blanks)
        self.assertEqual(told, blanks)


if __name__ == "__main__":
    unittest.main()
