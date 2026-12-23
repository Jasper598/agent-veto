"""uninstall after a power cut: in the middle of uninstall, or of init."""

import unittest

from install_scene import Installing
from stand_ins import cut_everywhere


class PowerCut(Installing):
    def test_uninstall_cut_anywhere_is_finished_by_running_it_again(self):
        def prepare():
            project, linked = self.messy()
            before = self.owned(project, linked)
            self.init(project)
            return project, (linked, before)

        cut_everywhere(self, prepare, ["uninstall", "--yes"], self.check_gone, at_least=7)

    def test_init_cut_anywhere_can_be_undone_by_uninstall(self):
        def prepare():
            project, linked = self.messy()
            return project, (linked, self.owned(project, linked))

        cut_everywhere(self, prepare, ["init", "--yes"], self.check_gone, at_least=7,
                       again=["uninstall", "--yes"])


if __name__ == "__main__":
    unittest.main()
