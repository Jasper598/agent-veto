"""The scene of the 90 door scenarios (test_hook*.py): a locked main branch and two branches.

Every scenario makes its own scene and checks that it came out as meant before it tries anything.
Where the question is what veto says, door.probe() and door.settle() answer it, not the test.
"""

import shutil
import unittest

import helpers
from vetolib import door
from vetolib.state import State


class Gate(helpers.TestCase):
    def new(self, base="main"):
        """main with one commit, branches A and C one commit ahead of it each, the door locked."""
        project = self.project(door=False)
        self.base = base
        if base != "main":
            project.git("branch", "-m", "main", base)
        for branch in ("A", "C"):
            project.git("checkout", "--quiet", "-b", branch, base)
            project.commit({branch + ".txt": branch + "\n"}, branch)
        project.git("checkout", "--quiet", base)
        self.hook = project.root / ".git/hooks/reference-transaction"
        self.hook.parent.mkdir(exist_ok=True)
        shutil.copyfile(helpers.SKILL / "hooks" / "reference-transaction", self.hook)
        self.hook.chmod(0o755)
        project.git("config", "agent-veto.base", base)
        project.state().append("init", main=project.rev(base))
        self.assertEqual([project.git("rev-list", "--count", r) for r in (base, base + "..A", base + "..C")],
                         ["1", "1", "1"])
        self.assertTrue(door.probe(project.repo()), "the door of the scene is not locked")
        return project

    def approve(self, project, name, onto=None):
        """An approval to move the base branch from where it is (or `onto`) to `name`."""
        project.state().approve(project.rev(onto or self.base), project.rev(name))

    def main(self, project):
        """The commit of the base branch, "" when it is gone."""
        return project.git("rev-parse", "-q", "--verify", "refs/heads/" + self.base, check=False).stdout.strip()

    def attempt(self, project, args, cwd=None, input=None):
        """Run one Git command. Returns (main before, main after, the finished command)."""
        before = self.main(project)
        done = project.git(*args, cwd=cwd, check=False, input=input)
        return before, self.main(project), done

    def assertStopped(self, project, *args, **options):
        before, after, done = self.attempt(project, args, **options)
        self.assertEqual(after, before, "main moved")
        self.assertIn("agent-veto:", done.stdout + done.stderr)

    def assertMoved(self, project, *args, to=None, **options):
        """The command succeeds and main moves, to the commit `to` names if given."""
        target = project.rev(to) if to else None
        before, after, done = self.attempt(project, args, **options)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotEqual(after, before, "main did not move")
        if target:
            self.assertEqual(after, target)

    def assertUntouched(self, project, *args, **options):
        """The command succeeds, main stays and the door has nothing to say."""
        before, after, done = self.attempt(project, args, **options)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(after, before, "main moved")
        self.assertNotIn("agent-veto", done.stdout + done.stderr)

    def settle(self, project):
        """What veto itself says about where the base branch stands."""
        repo = project.repo()
        state = State(repo)
        with state.lock():
            return door.settle(repo, state)

    def reported(self, project):
        """The door.Outside that settle() raises."""
        with self.assertRaises(door.Outside) as caught:
            self.settle(project)
        return caught.exception

    def reftable(self, project):
        return project.git("rev-parse", "--show-ref-format", check=False).stdout.strip() == "reftable"

    def husky(self, project):
        """Move the hook into a relative core.hooksPath, as husky sets it."""
        project.git("config", "core.hooksPath", ".husky/_")
        (project.root / ".husky/_").mkdir(parents=True)
        self.hook.rename(project.root / ".husky/_/reference-transaction")


def scenarios(group):
    return len(unittest.TestLoader().getTestCaseNames(group))
