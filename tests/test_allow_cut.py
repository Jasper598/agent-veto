"""veto allow of the owner's own work with the power cut after each change, then run again."""

import unittest

from allow_scene import Allowing
from stand_ins import FakeOrca, cut_everywhere, said


class PowerCut(Allowing):
    def two_edited(self, staged):
        project = self.scene()
        project.write("a.txt", "new a\n")
        project.write("b.txt", "new b\n")
        if staged:
            project.git("add", "a.txt")
            expected = {"tree": self.tree_with(project, ["a.txt"]), "subject": "Owner's own change: a.txt",
                        "edited": ["b.txt"]}
        else:
            expected = {"tree": self.tree_with(project, ["a.txt", "b.txt"]),
                        "subject": "Owner's own change: a.txt, b.txt", "edited": []}
        return project, expected

    def tree_with(self, project, paths):
        """The tree main would have with those files, built in a scratch index."""
        twin = self.folder / "tree twin"
        project.git("worktree", "add", "--quiet", "--detach", twin, "main")
        for path in paths:
            (twin / path).write_bytes((project.root / path).read_bytes())
        project.git("add", "--all", cwd=twin)
        tree = project.git("write-tree", cwd=twin)
        project.git("worktree", "remove", "--force", twin)
        return tree

    def test_one_of_two_edited_files_with_an_item(self):
        orca = FakeOrca(self)
        orca.events(said("go", answers=None))

        def prepare():
            project, expected = self.two_edited(staged=True)
            return project, (expected, [], "7:e2")

        cut_everywhere(self, prepare, ["allow", "--item", "7"], self.check_cut, at_least=4)

    def test_every_edited_file_with_said(self):
        def prepare():
            project, expected = self.two_edited(staged=False)
            return project, (expected, [], None)

        cut_everywhere(self, prepare, ["allow", "--said", "go"], self.check_cut, at_least=5)


if __name__ == "__main__":
    unittest.main()
