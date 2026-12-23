"""veto allow of a branch, or of commits from outside, with the power cut after each change."""

import unittest

from allow_scene import Allowing
from stand_ins import FakeOrca, cut_everywhere, said


class PowerCut(Allowing):
    def test_a_branch(self):
        orca = FakeOrca(self)
        orca.events(said("go", answers=None))

        def prepare():
            project = self.scene()
            project.state().hand_in("login", project.work("login", {"c.txt": "c\n"}, "add c"))
            expected = {"tree": project.git("rev-parse", "login^{tree}"), "subject": "add c (login)",
                        "edited": []}
            return project, (expected, ["login"], "7:e2")

        cut_everywhere(self, prepare, ["allow", "login", "--item", "7"], self.check_cut, at_least=5)

    def test_claiming_commits_from_outside(self):
        def prepare():
            project = self.scene()
            project.unguarded("commit", "--quiet", "--allow-empty", "-m", "outside")
            project.write("a.txt", "kept out\n")
            expected = {"tree": project.git("rev-parse", "main^{tree}"), "subject": "outside",
                        "edited": ["a.txt"]}
            return project, (expected, [], None)

        cut_everywhere(self, prepare, ["allow", "--said", "go"], self.check_cut, at_least=1)


if __name__ == "__main__":
    unittest.main()
