"""init with the power cut after each of its changes, then run again."""

import unittest

from install_scene import Installing
from stand_ins import cut_everywhere
from vetolib import config, door


class PowerCut(Installing):
    def test_init_cut_anywhere_is_finished_by_running_it_again(self):
        def prepare():
            project, linked = self.messy()
            return project, (linked, self.owned(project, linked))

        def check(project, seen):
            linked, before = seen
            for root in (project.root, linked):
                self.assertTrue(door.probe(project.repo(), root))
            self.assertEqual(sorted(self.lines(project)), sorted(
                ["*.log", ".shared_agent/", ".worktrees/", "/.husky/_/reference-transaction",
                 "/.husky/_/reference-transaction.before-veto"]))
            self.assertEqual([e["kind"] for e in project.state().entries()], ["init"])
            config.load(project.repo())
            self.uninstall(project)
            self.assertEqual(self.owned(project, linked), before)

        cut_everywhere(self, prepare, ["init", "--yes"], check, at_least=7)


if __name__ == "__main__":
    unittest.main()
