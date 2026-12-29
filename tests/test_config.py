"""vetolib/config.py: appendix A of the handbook, and the path patterns."""

import unittest

import helpers
from vetolib import config
from vetolib.repo import Attention

FULL = '''base = "main"
setup = []
test = ["python3 -m pytest -q"]
test_minutes = 30
language = "Simplified Chinese"
secrets_ok = []
generated = ["*.lock", "package-lock.json", "pnpm-lock.yaml", "dist/**"]

[[writers]]
agent = "claude"
model = "claude-sonnet-5-6"
effort = "high"

[[advisers]]
agent = "codex"
model = "gpt-6.3-astra"
effort = "high"

[[advisers]]
agent = "claude"
model = "claude-opus-5-6"
effort = "high"
'''


class Load(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project()

    def load(self, text):
        self.project_.write(".shared_agent/config.toml", text)
        return config.load(self.project_.repo())

    def wrong(self, text, *names):
        with self.assertRaises(Attention) as caught:
            self.load(text)
        for name in names:
            self.assertIn(name, str(caught.exception))

    def test_the_example_of_the_handbook(self):
        settings = self.load(FULL)
        self.assertEqual((settings.base, settings.test, settings.test_minutes, settings.language),
                         ("main", ["python3 -m pytest -q"], 30, "Simplified Chinese"))
        self.assertEqual(settings.writers, [config.Agent("claude", "claude-sonnet-5-6", "high")])
        self.assertEqual([a.agent for a in settings.advisers], ["codex", "claude"])
        self.assertEqual(settings.generated[-1], "dist/**")

    def test_three_may_be_left_out(self):
        lines = [line for line in FULL.split("\n") if not line.startswith(("setup", "secrets_ok", "generated"))]
        settings = self.load("\n".join(lines))
        self.assertEqual((settings.setup, settings.secrets_ok, settings.generated), ([], [], []))

    def test_each_other_one_is_named_when_missing(self):
        for name in ("base", "test", "test_minutes", "language"):
            lines = [line for line in FULL.split("\n") if not line.startswith(name + " =")]
            self.wrong("\n".join(lines), name + " is missing")
        self.wrong(FULL.split("[[writers]]")[0], "writers is missing")
        self.wrong(FULL.split("[[advisers]]")[0], "advisers is missing")
        self.wrong(FULL.replace('model = "gpt-6.3-astra"\n', ""), "advisers[1].model is missing")

    def test_wrong_kind(self):
        for old, new, name in (('base = "main"', "base = 1", "base"),
                               ("setup = []", 'setup = "make"', "setup"),
                               ('test = ["python3 -m pytest -q"]', "test = [1]", "test must"),
                               ("test_minutes = 30", 'test_minutes = "30"', "test_minutes"),
                               ("test_minutes = 30", "test_minutes = 0", "test_minutes"),
                               ("test_minutes = 30", "test_minutes = true", "test_minutes"),
                               ("test_minutes = 30", "test_minutes = inf", "test_minutes"),
                               ("test_minutes = 30", "test_minutes = nan", "test_minutes"),
                               ("test_minutes = 30", "test_minutes = -inf", "test_minutes"),
                               ("test_minutes = 30", "test_minutes = 1" + "0" * 400, "test_minutes"),
                               ('language = "Simplified Chinese"', 'language = ""', "language"),
                               ("secrets_ok = []", "secrets_ok = {}", "secrets_ok"),
                               ('agent = "codex"', 'agent = "api"', "advisers[1].agent"),  # without api_base
                               ('effort = "high"', "effort = 3", "writers[1].effort")):
            self.wrong(FULL.replace(old, new, 1), name)
        self.wrong("writers = []\n" + FULL.split("[[writers]]")[0], "writers")

    def test_unknown_names(self):
        self.wrong("tests = []\n" + FULL, "unknown setting tests")
        self.wrong(FULL + 'colour = "red"\n', "unknown setting advisers[2].colour")

    def test_no_file_and_no_toml(self):
        with self.assertRaisesRegex(Attention, "veto init"):
            config.load(self.project_.repo())
        self.wrong("base =", "cannot be read")

    def test_another_base_than_the_door(self):
        self.wrong(FULL.replace('base = "main"', 'base = "master"'), '"master"', '"main"', "agent-veto.base")

    def test_helpers_write_a_file_that_loads(self):
        self.project_.configure(test=["true"], secrets_ok=["fakes/**"])
        self.assertEqual(config.load(self.project_.repo()).secrets_ok, ["fakes/**"])


class Patterns(unittest.TestCase):
    def test_matches(self):
        for pattern, yes, no in (
                ("*.lock", ["a.lock", "deep/er/b.lock"], ["a.lock.bak", "a.lock/b"]),
                ("package-lock.json", ["package-lock.json", "web/package-lock.json"], ["my-package-lock.json"]),
                ("dist/**", ["dist/a", "dist/b/c.js"], ["dist", "web/dist/a", "distx/a"]),
                ("tests/fakes/*", ["tests/fakes/a"], ["tests/fakes/b/a"]),
                ("**/fakes/**", ["fakes/a", "x/y/fakes/a/b"], ["myfakes/a"]),
                ("a/**/z", ["a/z", "a/b/c/z"], ["a/bz"]),
                ("/top.txt", ["top.txt"], ["sub/top.txt"]),
                ("app/[id]/?.js", ["app/[id]/a.js"], ["app/i/a.js", "app/[id]/ab.js"]),
        ):
            for path in yes:
                self.assertTrue(config.matches(path, [pattern]), (pattern, path))
            for path in no:
                self.assertFalse(config.matches(path, [pattern]), (pattern, path))
        self.assertFalse(config.matches("a", []))


if __name__ == "__main__":
    unittest.main()
