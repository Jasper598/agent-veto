"""uninstall with the power cut after each of its changes, then init."""

import unittest

from install_scene import Installing
from stand_ins import cut_everywhere
from vetolib import door


class PowerCut(Installing):
    def test_uninstall_cut_anywhere_can_be_followed_by_init(self):
        def prepare():
            project, linked = self.messy()
            before = self.owned(project, linked)
            self.init(project)
            return project, (linked, before)

        def check(project, seen):
            linked, before = seen
            for root in (project.root, linked):
                self.assertTrue(door.probe(project.repo(), root))
            self.uninstall(project)
            self.check_gone(project, seen)

        cut_everywhere(self, prepare, ["uninstall", "--yes"], check, at_least=7, again=["init", "--yes"])


if __name__ == "__main__":
    unittest.main()
