"""Shared by the tests of allow: the scene and what they look at."""

import helpers

BASE_FILES = {"a.txt": "a\n", "b.txt": "b\n", "gone.txt": "g\n", ".gitignore": "*.local\n"}


class Allowing(helpers.TestCase):
    def scene(self, **settings):
        project = self.project(BASE_FILES)
        project.configure(**settings)
        return project

    def allow(self, project, *args, code=0):
        done = project.veto("allow", *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def came_in(self, project):
        return [entry for entry in project.state().entries() if entry["kind"] == "in"]

    def subject(self, project):
        return project.git("log", "-1", "--format=%s", "main")

    def in_main(self, project, path):
        return project.git("show", "main:" + path)

    def edited(self, project):
        return project.git("diff", "--name-only", "HEAD").split()

    def check_cut(self, project, seen):
        """After a cut and a second run: the same things in once, and nothing else taken."""
        expected, branches, answer = seen
        self.assertEqual(project.git("rev-parse", "main^{tree}"), expected["tree"])
        self.assertEqual(self.subject(project), expected["subject"])
        self.assertEqual(self.edited(project), expected["edited"])
        self.assertEqual([(e["branches"], e["answer"], e["owner"]) for e in self.came_in(project)],
                         [(branches, answer, "go")])
        self.assertEqual(project.state().waiting(), [])
        self.assertEqual(project.state().checkout_paths(), [])
        self.assertEqual([w.path for w in project.repo().worktrees() if w.path.name.startswith("veto-")], [])
