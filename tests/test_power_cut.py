"""Power cuts (handbook 7, point 8): merge, allow, init and uninstall, cut after each change, and the
end of safe mode. A cut never leads into safe mode: run again, the command would stop there.

Every scene is made once. For each change that a command makes there is a copy of the scene, in
which the power goes right after that change; the command is run again, and what is then there is
compared with what a run that was never cut leaves. The copies run side by side, fewer of them on Windows.
"""

import collections
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import helpers
from allow_scene import Allowing
from install_scene import Installing
from merge_helpers import BROKEN, answers, good
from stand_ins import FakeOrca, cut_everywhere, quiet, said, snapshot
from vetolib import door, safe_mode


def same(expected, seen):
    """What differs between two dicts of what was seen, or None."""
    wrong = ["%s is %r instead of %r" % (name, seen[name], expected[name])
             for name in expected if seen[name] != expected[name]]
    return "\n".join(wrong) or None


def checkout(project):
    """The content of every file in the main checkout, ignored and uncommitted ones included."""
    found = snapshot(project.root, skip=(".git", ".shared_agent"))
    return {os.path.relpath(path, project.root): what for path, what in found.items()}


def leftovers(project):
    """Temporary checkouts that are still there, on record, in Git or on disk."""
    repo = project.repo()
    return (project.state().checkout_paths()
            + [w.path.name for w in repo.worktrees() if w.path.name.startswith("veto-")]
            + os.listdir(project.root.parent / "tmp"))


# --- veto merge

MERGE_TEST = helpers.missing("check_broken.py")


def merge_scene(folder):
    """Five drafts that other writers handed in, and one more for the command itself."""
    project = helpers.Project(folder, {"readme.txt": "base\n"})
    project.configure(test=[MERGE_TEST])
    project.start_version()
    drafts = {"good": good("good"), "bad": BROKEN, "secret": {"key.txt": helpers.FAKE_KEY + "\n"},
              "clash": {"good.py": "VALUE = 2\n"}, "good2": good("good2"), "late": good("late")}
    for name, files in drafts.items():
        commit = project.work(name, files)
        project.git("worktree", "remove", project.worktree(name))
        if name != "late":
            project.state().hand_in(name, commit)
    return project


def merge_observe(project, done, veto):
    record = project.state().entries()
    came_in = [branch for e in record if e["kind"] == "in" for branch in e["branches"]]
    backs = collections.Counter((e["branch"], e["why"]) for e in record if e["kind"] == "back")
    last = {e["branch"]: e["why"] for e in record if e["kind"] == "back"}
    return {
        "what came in, in order": came_in,
        "the answer for each branch": {**last, **dict.fromkeys(came_in, "in")},
        "the answer to the command": answers(done.stdout).get("late"),
        "sent back": backs,
        "waiting": [e["branch"] for e in project.state().waiting()],
        "files": project.git("rev-parse", "main^{tree}"),
        "the checkout": checkout(project),
        "not committed": project.git("status", "--porcelain"),
        "temporary checkouts": leftovers(project),
    }


def merge_differs(expected, seen):
    # Running again is handing in again: a refusal may be on record once more, never more than that.
    once, now = expected["sent back"], seen["sent back"]
    if set(now) != set(once) or any(not once[key] <= now[key] <= once[key] + 1 for key in once):
        return "sent back is %r instead of %r" % (dict(now), dict(once))
    return same({**expected, "sent back": None}, {**seen, "sent back": None})


# --- veto allow


def allow_scene(folder, edited=(), staged=(), outside=False, branch=False):
    maker = Allowing()
    maker.folder = folder
    project = maker.scene()
    if outside:
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "outside")
    if branch:
        project.state().hand_in("login", project.work("login", {"c.txt": "c\n"}, "add c"))
    for name in edited:
        project.write(name, "new " + name + "\n")
    if staged:
        project.git("add", *staged)
    return project


def allow_observe(project, done, veto):
    return {
        "what came in": [(e["branches"], e["tested"], e["answer"], e["owner"])
                         for e in project.state().entries() if e["kind"] == "in"],
        "files": project.git("rev-parse", "main^{tree}"),
        "title": project.git("log", "-1", "--format=%s", "main"),
        "the checkout": checkout(project),
        "not committed": project.git("status", "--porcelain"),
        "sent back": [e["branch"] for e in project.state().entries() if e["kind"] == "back"],
        "waiting": [e["branch"] for e in project.state().waiting()],
        "temporary checkouts": leftovers(project),
    }


# --- veto init and uninstall


def install_scene(folder, installed=False, env=None):
    """The scene with the most to do, and its files as they were before veto."""
    maker = Installing()
    maker.folder = folder
    project, linked = maker.messy()
    before = owners_files(project)
    if installed:
        done = subprocess.run(
            [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "init", "--yes"],
            cwd=project.root, env=env, capture_output=True, encoding="utf-8", errors="replace")
        assert done.returncode == 0, done.stdout + done.stderr
    return project, before


def linked_of(project):
    return project.root.parent / (project.root.name + " login")


def owners_files(project):
    """Installing.owned() and the names in .git, the same in every copy of the scene."""
    found = Installing().owned(project, linked_of(project))
    named = {os.path.relpath(path, project.root.parent): what for path, what in found.items()}
    return {**named, "in .git": sorted(set(os.listdir(project.root / ".git")) - {"agent-veto"})}


def removed(project, before):
    shared = project.root / ".shared_agent"
    return {"the owner's files are as before": owners_files(project) == before,
            "beside the settings": sorted(set(os.listdir(shared) if shared.exists() else []) - {"config.toml"}),
            "records left": (project.root / ".git" / "agent-veto").exists(),
            "temporary checkouts": leftovers(project)}


GONE = {"the owner's files are as before": True, "beside the settings": [], "records left": False,
        "temporary checkouts": []}
LOCKED = {"locked": [True, True], "record": ["init"], "temporary files": [], **GONE}


def installed(project, before, veto):
    """How an installation stands, and whether uninstalling it gives everything back."""
    seen = {
        "locked": [door.probe(project.repo(), root) for root in (project.root, linked_of(project))],
        "excluded": sorted((project.root / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()),
        "settings": (project.root / ".shared_agent" / "config.toml").read_text(encoding="utf-8"),
        "record": [e["kind"] for e in project.state().entries()],
        # Looked for before uninstalling, which would clear them away too.
        "temporary files": [path.name for path in project.root.parent.rglob(".veto-tmp-*")
                            if "agent-veto" not in path.parts],
    }
    done = veto(project, ["uninstall", "--yes"])
    assert done.returncode == 0, done.stdout + done.stderr
    return {**seen, **removed(project, before)}


# --- the end of safe mode, which veto init --yes does


def leave_scene(folder):
    """In safe mode after a move that was approved and not written down, with a draft that waits."""
    maker = Allowing()
    maker.folder = folder
    project = maker.scene()
    old, new = project.rev(), project.work("login", {"c.txt": "c\n"})
    project.state().approve(old, new, branches=["login"], tested=True)
    project.git("merge", "--quiet", "--ff-only", "login")
    project.state().hand_in("search", project.work("search", {"d.txt": "d\n"}))
    safe_mode.enter(project.repo(), "merge", RuntimeError("met by the test"))
    return project


def leave_observe(project, done, veto):
    record = project.state().entries()
    return {
        "record": [e["kind"] for e in record],
        "answers": [(e["answer"], e["owner"]) for e in record if e["kind"] == "safe-mode"],
        "in safe mode": safe_mode.current(project.repo()) is not None,
        "locked": door.probe(project.repo()),
        "waiting": [e["branch"] for e in project.state().waiting()],
        "the checkout": checkout(project),
        "temporary checkouts": leftovers(project),
    }


def cut_leave(folder, pool, env):
    right = {"record": ["init", "in", "safe-mode"], "answers": [("7:e2", "go")], "in safe mode": False,
             "locked": True, "waiting": ["search"], "temporary checkouts": []}
    return cut_everywhere(pool, leave_scene(folder), ["init", "--yes", "--item", "7"], leave_observe, env, right,
                          same)


# --- the scenarios: name -> function(folder, pool, env) giving cut_everywhere()'s result


def cut_merge(folder, pool, env):
    right = {
        "what came in, in order": ["good", "good2", "late"],
        "the answer for each branch": {"good": "in", "good2": "in", "late": "in", "bad": "tests",
                                       "secret": "secret", "clash": "conflict"},
        "sent back": collections.Counter([("bad", "tests"), ("secret", "secret"), ("clash", "conflict")]),
        "waiting": [], "not committed": "", "temporary checkouts": [],
    }
    return cut_everywhere(pool, merge_scene(folder), ["merge", "late"], merge_observe, env, right, merge_differs)


def cut_allow(args, branches=(), answer=None, title="Owner's own change: a.txt, b.txt", left="", **scene):
    """`left`: what `git status` shows afterwards, which is what was not let in."""
    def scenario(folder, pool, env):
        right = {"what came in": [(list(branches), False, answer, "go")], "title": title,
                 "not committed": left, "sent back": [], "waiting": [], "temporary checkouts": []}
        return cut_everywhere(pool, allow_scene(folder, **scene), ["allow", *args], allow_observe, env, right,
                              same)
    return scenario


def cut_install(command, installed_before=False, again=None):
    def scenario(folder, pool, env):
        project, before = install_scene(folder, installed_before, env)
        last = (again or command)[0]

        def observe(twin, done, veto):
            return installed(twin, before, veto) if last == "init" else removed(twin, before)

        right = LOCKED if last == "init" else GONE
        return cut_everywhere(pool, project, command, observe, env, right, same, again=again)
    return scenario


SCENARIOS = {
    "merge": cut_merge,
    "leave safe mode": cut_leave,
    "allow staged": cut_allow(["--item", "7"], answer="7:e2", title="Owner's own change: a.txt", left=" M b.txt",
                              edited=("a.txt", "b.txt"), staged=("a.txt",)),
    "allow edited": cut_allow(["--said", "go"], edited=("a.txt", "b.txt")),
    "allow branch": cut_allow(["login", "--item", "7"], branches=["login"], answer="7:e2", title="add c (login)",
                              branch=True),
    "allow outside": cut_allow(["--said", "go", "--outside"], title="outside", left=" M a.txt", edited=("a.txt",),
                               outside=True),
    "init": cut_install(["init", "--yes"]),
    "uninstall": cut_install(["uninstall", "--yes"], installed_before=True),
    "init, then uninstall": cut_install(["init", "--yes"], again=["uninstall", "--yes"]),
    "uninstall, then init": cut_install(["uninstall", "--yes"], installed_before=True, again=["init", "--yes"]),
}


def at_once(windows, processors):
    """(cuts, scenes) that run side by side. Each of them starts programs of its own, which is slow on Windows:
    there four at a time, or one for each processor where there are fewer, also when tests/run.py runs other test
    files beside this one (one at a time, the cuts alone took about as long as CI allows for all the tests).
    Elsewhere a cut for each processor, and every scene."""
    if not windows:
        return processors, len(SCENARIOS)
    cuts = min(4, processors or 4)
    return cuts, cuts


class AtOnce(unittest.TestCase):
    def test_on_windows_no_more_than_four_cuts_run_at_once(self):
        self.assertEqual(at_once(True, 32), (4, 4))
        self.assertEqual(at_once(True, 2), (2, 2))
        self.assertEqual(at_once(True, None), (4, 4))
        self.assertEqual(at_once(False, 32), (32, len(SCENARIOS)))


class PowerCut(unittest.TestCase):
    """setUpClass hands every scenario out, as many at once as at_once() says; each test looks at one of them."""

    @classmethod
    def setUpClass(cls):
        folder = Path(tempfile.mkdtemp(prefix="cuts "))
        cls.addClassCleanup(shutil.rmtree, folder, ignore_errors=True)
        clis = folder / "model clis"
        clis.mkdir()
        for name in ("claude", "codex"):
            quiet(clis, name)
        maker = Installing()
        maker.folder = folder
        FakeOrca(maker).events(said("go", answers=None))
        cls.addClassCleanup(maker.doCleanups)
        path = mock.patch.dict(os.environ, PATH=str(clis) + os.pathsep + os.environ["PATH"])
        path.start()
        cls.addClassCleanup(path.stop)
        env = dict(os.environ)
        cuts, scenes = at_once(helpers.WINDOWS, os.cpu_count())
        pool = ThreadPoolExecutor(max_workers=cuts)
        drivers = ThreadPoolExecutor(max_workers=scenes)
        cls.addClassCleanup(pool.shutdown)
        cls.addClassCleanup(drivers.shutdown)
        cls.results = {}
        for number, (name, scenario) in enumerate(SCENARIOS.items()):
            own = folder / str(number) / "scene"  # its copies go beside it
            own.mkdir(parents=True)
            cls.results[name] = drivers.submit(scenario, own, pool, env)

    def check(self, name, *changes):
        """Nothing went wrong after any change, and the kinds of `changes` were among those cut."""
        steps, wrong = self.results[name].result()
        self.assertEqual(wrong, [], "%d of %d cuts went wrong" % (len(wrong), len(steps)))
        for change in changes:
            self.assertIn(change, steps)

    def test_merge(self):
        self.check("merge", "new file queue", "new file approvals", "new file checkouts", "replace queue", "unlink queue", "record back", "record in", "replace approvals",
                   "git merge", "git worktree add", "git worktree remove", "test command started",
                   "test command ended")

    def test_allow_of_what_the_owner_staged_with_an_item(self):
        self.check("allow staged", "replace approvals", "git commit-tree", "git update-ref", "record in")

    def test_allow_of_every_edited_file_with_said(self):
        self.check("allow edited", "git update-index", "replace approvals", "git update-ref", "record in")

    def test_allow_of_a_branch(self):
        self.check("allow branch", "git worktree add", "git merge", "git worktree remove", "record in",
                   "unlink queue")

    def test_allow_claiming_commits_from_outside(self):
        self.check("allow outside", "replace approvals", "record in")

    def test_init(self):
        self.check("init", "new file agent-veto", "new file .shared_agent", "new file info", "new file _",
                   "replace agent-veto", "rename _", "git config", "record init")

    def test_uninstall(self):
        self.check("uninstall", "new file .git", "new file info", "replace _", "git config", "rmdir .git")

    def test_leaving_safe_mode(self):
        self.check("leave safe mode", "record in", "record safe-mode", "unlink agent-veto")

    def test_init_cut_and_undone_by_uninstall(self):
        self.check("init, then uninstall", "git config")

    def test_uninstall_cut_and_followed_by_init(self):
        self.check("uninstall, then init", "git config")


if __name__ == "__main__":
    unittest.main()
