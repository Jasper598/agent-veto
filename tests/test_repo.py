"""vetolib/repo.py, and the entry point scripts/veto.py."""

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import helpers
from stand_ins import program
from vetolib.repo import Attention, GitError, Repo

# A git whose `worktree list` fails: TRIES is where each try is noted, FAILURES how many of them fail.
FLAKY_GIT = """
import subprocess, sys

if sys.argv[1:3] == ["worktree", "list"]:
    with open(TRIES, "a", encoding="utf-8") as tries:
        tries.write("try\\n")
    with open(TRIES, encoding="utf-8") as tries:
        if len(tries.read().split()) <= FAILURES:
            print("fatal: failed to read commondir", file=sys.stderr)
            sys.exit(128)
sys.exit(subprocess.call([GIT, *sys.argv[1:]]))
"""


class Finding(helpers.TestCase):
    def test_main_worktree_from_a_subfolder_and_from_a_linked_worktree(self):
        project = self.project()
        linked = project.worktree("login")
        project.write("src/deep/a.txt", "a")
        for start in (project.root, project.root / "src" / "deep", linked, project.root / ".git"):
            repo = Repo(start)
            self.assertEqual((repo.root, repo.common, repo.base),
                             (project.root, project.root / ".git", "main"), start)
        self.assertEqual(Repo(linked).worktrees()[0].path, project.root)

    def test_repository_without_veto_has_no_base(self):
        repo = self.project(door=False).repo()
        self.assertIsNone(repo.base)
        self.assertIsNone(repo.home())

    def test_outside_a_repository(self):
        with self.assertRaisesRegex(GitError, "not a git repository"):
            Repo(self.folder)
        with self.assertRaisesRegex(Attention, "not a directory"):
            Repo(self.folder / "nowhere")

    def test_git_variables_from_an_alias_or_hook_are_ignored(self):
        project, other = self.project(), self.project()
        outside = {"GIT_DIR": str(other.root / ".git"), "GIT_WORK_TREE": str(other.root),
                   "GIT_INDEX_FILE": str(self.folder / "index"), "GIT_CONFIG_PARAMETERS": "'agent-veto.base=x'"}
        with mock.patch.dict(os.environ, outside):
            repo = project.repo()
            self.assertEqual((repo.root, repo.base), (project.root, "main"))
            self.assertEqual(repo.git("status", "--porcelain"), "")

    def flaky_git(self, failures):
        """A `git` first on PATH whose `worktree list` fails `failures` times. Returns (PATH, tries)."""
        folder, tries = self.folder / "flaky", self.folder / "tries"
        folder.mkdir()
        program(folder, "git", "TRIES, FAILURES, GIT = %r, %d, %r\n" % (str(tries), failures, shutil.which("git"))
                + FLAKY_GIT)
        return "%s%s%s" % (folder, os.pathsep, os.environ["PATH"]), tries

    def test_a_worktree_list_that_fails_for_a_moment_is_asked_again(self):
        project = self.project()
        path, tries = self.flaky_git(1)
        with mock.patch.dict(os.environ, {"PATH": path}):
            self.assertEqual(Repo(project.root).worktrees()[0].path, project.root)
        self.assertEqual(len(tries.read_text(encoding="utf-8").split()), 3)  # failed, again, and worktrees()

    def test_a_worktree_list_that_keeps_failing_is_reported(self):
        project = self.project()
        path, tries = self.flaky_git(1000)
        with mock.patch.dict(os.environ, {"PATH": path}):
            with self.assertRaisesRegex(GitError, "failed to read commondir"):
                Repo(project.root)
        self.assertEqual(len(tries.read_text(encoding="utf-8").split()), 6)

    def test_replace_objects_are_ignored(self):
        project = self.project()
        first = project.rev()
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "real")
        second = project.rev()
        project.git("replace", second, first)
        self.assertEqual(project.repo().git("log", "-1", "--format=%s", second), "real")

    def test_a_failing_command_says_what_git_said(self):
        repo = self.project().repo()
        with self.assertRaises(Attention) as caught:
            repo.git("checkout", "no-such-branch")
        self.assertIn("git checkout no-such-branch", str(caught.exception))
        self.assertIn("did not match", caught.exception.stderr)
        self.assertEqual(repo.git("checkout", "no-such-branch", ok=False).returncode, 1)

    def test_input_and_extra_environment(self):
        repo = self.project().repo()
        blob = repo.git("hash-object", "-w", "--stdin", input="hello\n")
        self.assertEqual(repo.git("cat-file", "blob", blob), "hello")
        said = repo.git("var", "GIT_AUTHOR_IDENT", env={"GIT_AUTHOR_NAME": "Somebody"})
        self.assertTrue(said.startswith("Somebody "))

    def test_a_branch_is_found_by_its_exact_name_only(self):
        project = self.project()
        first = project.rev()
        tip = project.work("team/login", {"a.txt": "a"})
        project.git("tag", "release", first)
        repo = project.repo()
        self.assertEqual(repo.branch_tip("team/login"), tip)
        self.assertEqual(repo.branch_tip("main"), first)
        for name in ("team/login~0", "main~0", "main^", "release", "refs/heads/main", "heads/main",
                     "team", "HEAD", first, ""):
            self.assertIsNone(repo.branch_tip(name), name)

    def test_rev_and_is_ancestor(self):
        project = self.project()
        old = project.rev()
        new = project.work("login", {"a.txt": "a"})
        repo = project.repo()
        self.assertEqual(repo.rev("refs/heads/login"), new)
        self.assertIsNone(repo.rev("refs/heads/nothing"))
        self.assertTrue(repo.is_ancestor(old, new))
        self.assertFalse(repo.is_ancestor(new, old))
        with self.assertRaises(GitError):
            repo.is_ancestor("0" * len(old), new)


class MovingMain(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project({"a.txt": "a\n", ".gitignore": "*.local\nbuild/\n"})
        self.old = self.project_.rev()

    def approved(self, files):
        project = self.project_
        new = project.work("change", files)
        project.state().approve(self.old, new)
        return new

    def test_in_the_checkout_that_has_it(self):
        new = self.approved({"new.txt": "new\n"})
        self.project_.write("a.txt", "my unsaved work\n")
        self.project_.repo().fast_forward(self.old, new)
        self.assertEqual(self.project_.rev(), new)
        self.assertEqual((self.project_.root / "new.txt").read_text(encoding="utf-8"), "new\n")
        self.assertEqual((self.project_.root / "a.txt").read_text(encoding="utf-8"), "my unsaved work\n")

    def test_a_project_that_squashes_merges_by_default(self):
        new = self.approved({"new.txt": "new\n"})
        self.project_.git("config", "branch.main.mergeoptions", "--squash")
        self.project_.repo().fast_forward(self.old, new)
        self.assertEqual(self.project_.rev(), new)
        self.assertEqual(self.project_.git("status", "--porcelain"), "")

    def test_when_it_is_checked_out_nowhere(self):
        new = self.approved({"new.txt": "new\n"})
        self.project_.git("checkout", "--quiet", "-b", "elsewhere")
        repo = self.project_.repo()
        self.assertIsNone(repo.home())
        repo.fast_forward(self.old, new)
        self.assertEqual(self.project_.rev(), new)
        self.assertFalse((self.project_.root / "new.txt").exists())

    def test_in_a_linked_worktree_that_has_it(self):
        new = self.approved({"new.txt": "new\n"})
        self.project_.git("checkout", "--quiet", "-b", "elsewhere")
        linked = self.folder / "main here"
        self.project_.git("worktree", "add", "--quiet", linked, "main")
        repo = self.project_.repo()
        self.assertEqual(repo.home(), linked)
        repo.fast_forward(self.old, new)
        self.assertEqual((linked / "new.txt").read_text(encoding="utf-8"), "new\n")

    def test_a_missing_checkout_of_main_is_not_moved_behind_its_back(self):
        new = self.approved({"new.txt": "new\n"})
        self.project_.git("checkout", "--quiet", "-b", "elsewhere")
        linked = self.folder / "on a disk"
        self.project_.git("worktree", "add", "--quiet", linked, "main")
        linked.rename(self.folder / "unplugged")
        with self.assertRaisesRegex(Attention, "not there"):
            self.project_.repo().fast_forward(self.old, new)
        self.assertEqual(self.project_.rev(), self.old)

    def refused(self, path, mine, incoming):
        """The owner has `mine` at `path`; the change brings `incoming`. Nothing may happen."""
        new = self.approved(incoming)
        target = self.project_.write(path, mine)
        with self.assertRaises(Attention) as caught:
            self.project_.repo().fast_forward(self.old, new)
        self.assertEqual(target.read_text(encoding="utf-8"), mine)
        self.assertEqual(self.project_.rev(), self.old)
        return str(caught.exception)

    def test_an_ignored_file_is_not_overwritten(self):
        said = self.refused("设置.local", "MINE", {"设置.local": "theirs"})
        self.assertIn("设置.local", said)

    def test_an_untracked_file_is_not_overwritten(self):
        self.assertIn("notes.txt", self.refused("notes.txt", "MINE", {"notes.txt": "theirs"}))

    def test_an_ignored_folder_is_not_replaced_by_a_file(self):
        self.assertIn("build", self.refused("build/keep", "MINE", {"build": "a file now"}))

    def test_edits_in_the_way_are_kept_even_with_autostash_on(self):
        self.project_.git("config", "merge.autoStash", "true")
        self.assertIn("a.txt", self.refused("a.txt", "MINE\n", {"a.txt": "theirs\n"}))
        self.assertEqual(self.project_.git("stash", "list"), "")

    def test_only_forward_from_where_it_is(self):
        new = self.approved({"new.txt": "new\n"})
        repo = self.project_.repo()
        with self.assertRaisesRegex(Attention, "any more"):
            repo.fast_forward(new, new)
        other = self.project_.work("other", {"o.txt": "o"}, at=self.old)
        repo.fast_forward(self.old, new)
        with self.assertRaisesRegex(Attention, "does not follow"):
            repo.fast_forward(new, other)

    def test_without_an_approval_git_refuses(self):
        new = self.project_.work("change", {"new.txt": "new\n"})
        self.project_.git("checkout", "--quiet", "-b", "elsewhere")
        with self.assertRaisesRegex(Attention, "agent-veto: no approval"):
            self.project_.repo().fast_forward(self.old, new)


class Combining(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project({"price.txt": "100\n"})

    def combine(self, *branches, check=None):
        repo, state = self.project_.repo(), self.project_.state()
        with state.temporary_checkout(repo.rev("refs/heads/main"), "merge") as checkout:
            results = [repo.combine(checkout, name, repo.rev("refs/heads/" + name)) for name in branches]
            if check:
                check(repo, checkout)
        return results

    def test_a_merge_commit_named_after_the_branch(self):
        self.project_.work("login", {"a.txt": "a"}, "Add the login page")

        def check(repo, checkout):
            self.assertEqual(repo.git("log", "-1", "--format=%s", cwd=checkout), "Add the login page (login)")
            self.assertEqual(len(repo.git("log", "-1", "--format=%P", cwd=checkout).split()), 2)

        self.assertEqual(self.combine("login", check=check), [[]])

    def test_a_commit_already_there_adds_nothing(self):
        self.project_.git("branch", "old")

        def check(repo, checkout):
            self.assertEqual(repo.git("rev-parse", "HEAD", cwd=checkout), repo.rev("refs/heads/main"))

        self.assertEqual(self.combine("old", check=check), [[]])

    def test_a_conflict_names_the_files_and_is_undone(self):
        self.project_.git("config", "rerere.enabled", "true")
        self.project_.git("config", "rerere.autoUpdate", "true")
        self.project_.work("x", {"price.txt": "99\n", "价格 表.txt": "x\n"})
        self.project_.work("y", {"price.txt": "98\n", "价格 表.txt": "y\n"})
        self.project_.work("z", {"z.txt": "z"})

        def check(repo, checkout):
            self.assertEqual(repo.git("status", "--porcelain", cwd=checkout), "")

        for _ in range(2):  # the second time rerere knows the conflict
            x, y, z = self.combine("x", "y", "z", check=check)
            self.assertEqual((x, sorted(y), z), ([], ["price.txt", "价格 表.txt"], []))

    @unittest.skipUnless(sys.platform == "linux", "only Linux takes such file names")
    def test_a_conflicting_file_name_that_is_not_utf8(self):
        name = os.fsdecode(b"caf\xe9.txt")
        self.project_.work("x", {name: "x\n"})
        self.project_.work("y", {name: "y\n"})
        self.assertEqual(self.combine("x", "y"), [[], [name]])

    def test_git_that_cannot_merge_is_not_a_conflict(self):
        self.project_.work("x", {"a.txt": "a"})
        self.project_.git("config", "merge.conflictStyle", "no-such-style")
        with self.assertRaises(Attention):
            self.combine("x")

    def test_a_strict_commit_message_hook_does_not_matter(self):
        self.project_.work("x", {"a.txt": "a"})
        for name in ("commit-msg", "pre-merge-commit"):
            hook = self.project_.write(".git/hooks/" + name, "#!/bin/sh\nexit 1\n")
            hook.chmod(0o755)
        self.assertEqual(self.combine("x"), [[]])

    def test_no_hook_of_the_project_runs_while_merging(self):
        self.project_.work("x", {"a.txt": "a", "price.txt": "99\n"})
        self.project_.work("y", {"price.txt": "98\n"})
        ran = self.folder / "ran"
        for name in ("prepare-commit-msg", "post-merge", "post-checkout", "post-index-change"):
            hook = self.project_.write(".git/hooks/" + name, '#!/bin/sh\ntouch "%s"\nexit 1\n' % ran.as_posix())
            hook.chmod(0o755)
        self.assertEqual(self.combine("x", "y"), [[], ["price.txt"]])  # merged, and a merge undone
        self.assertFalse(ran.exists())


class LeftByARefusedMerge(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project({"a.txt": "a\n"})
        self.tip = self.project_.work("team/login", {"a.txt": "changed\n", "new.txt": "new\n"})

    def left(self):
        repo = self.project_.repo()
        return repo.left_by_merge(repo.home())

    def refused(self, name="team/login"):
        done = self.project_.git("merge", "--quiet", "--ff-only", name, check=False)
        self.assertIn("agent-veto:", done.stderr)
        self.assertTrue((self.project_.root / "new.txt").exists())

    def test_names_the_branch_and_changes_nothing(self):
        self.refused()
        index = self.project_.root / ".git" / "index"
        before = (index.read_bytes(), self.project_.git("count-objects", "-v"), self.project_.rev())
        self.assertEqual(self.left(), ("team/login", self.tip))
        self.assertEqual((index.read_bytes(), self.project_.git("count-objects", "-v"), self.project_.rev()),
                         before)

    def test_a_remote_branch_too(self):
        self.project_.git("update-ref", "refs/remotes/origin/main", self.tip)
        self.project_.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        self.project_.git("worktree", "remove", "--force", self.project_.worktree("team/login"))
        self.project_.git("branch", "-D", "team/login")
        self.refused("origin/main")
        self.assertEqual(self.left(), ("origin/main", self.tip))

    def test_nothing_when_the_index_is_the_owners_own(self):
        self.project_.git("branch", "empty", self.project_.git(
            "commit-tree", "-p", "main", "-m", "nothing", "main^{tree}"))
        self.assertIsNone(self.left())  # clean, although "empty" holds the same files as the index
        self.refused()
        self.project_.git("add", "--", self.project_.write("mine.txt", "mine\n"))
        self.assertIsNone(self.left())  # more than the branch brought

    def test_nothing_once_the_branch_is_in(self):
        self.project_.unguarded("merge", "--quiet", "--ff-only", "team/login")
        self.project_.unguarded("add", "--", self.project_.write("later.txt", "later\n"))
        self.project_.unguarded("commit", "--quiet", "-m", "later")
        self.project_.git("read-tree", "team/login")  # the index goes back to what the branch holds
        self.assertIsNone(self.left())

    def test_nothing_while_files_are_unmerged(self):
        self.project_.unguarded("commit", "--quiet", "--allow-empty", "-m", "on")
        self.project_.write("a.txt", "mine\n")
        self.project_.unguarded("commit", "--quiet", "-am", "mine")
        self.assertEqual(self.project_.git("merge", "team/login", check=False).returncode, 1)
        self.assertIsNone(self.left())

    def test_no_checkout_of_main(self):
        self.project_.git("checkout", "--quiet", "-b", "elsewhere")
        self.assertIsNone(self.left())


class Runner(helpers.TestCase):
    """tests/run.py itself."""

    def run_tests(self, runner, *args):
        return subprocess.run([sys.executable, "-B", str(runner), *args], capture_output=True, encoding="utf-8",
                              errors="replace")

    def refused(self, content, mode):
        git = self.folder / ("git.exe" if helpers.WINDOWS else "git")
        git.write_text(content, encoding="utf-8")
        git.chmod(mode)
        done = self.run_tests(Path(__file__).with_name("run.py"), "--git", str(self.folder), "test_config.py")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("cannot be run", done.stderr)
        self.assertEqual(done.stdout, "")

    def test_it_counts_what_ran_and_what_was_skipped_and_fails_when_nothing_ran(self):
        runner = self.folder / "run.py"  # it runs the test files that lie next to it
        shutil.copy(Path(__file__).with_name("run.py"), runner)
        head = "import unittest\n\n\nclass Some(unittest.TestCase):\n"
        skipped = "    @unittest.skip('not here')\n    def test_skipped(self):\n        pass\n"
        one = "    def test_one(self):\n        pass\n\n"
        (self.folder / "test_some.py").write_text(head + one + skipped, encoding="utf-8")
        done = self.run_tests(runner)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("/ %s (os.name %s) / refs: " % (sys.platform, os.name), done.stdout.splitlines()[0])
        self.assertIn("ok   test_some (1 run, 1 skipped)\n1 tests run, 1 skipped, 0 file(s) failed\n", done.stdout)

        (self.folder / "test_none.py").write_text("import unittest\n", encoding="utf-8")  # a file without a test
        done = self.run_tests(runner)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("FAIL test_none (0 run)", done.stdout)

        (self.folder / "test_some.py").write_text(head + skipped, encoding="utf-8")  # nothing but what is skipped
        done = self.run_tests(runner, "test_some.py")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("FAIL no test ran\n0 tests run, 1 skipped, 0 file(s) failed\n", done.stdout)

    def test_a_test_that_skips_only_some_of_its_subtests_counts_as_run(self):
        runner = self.folder / "run.py"
        shutil.copy(Path(__file__).with_name("run.py"), runner)
        parts = ("import unittest\n\n\nclass Parts(unittest.TestCase):\n    def test_parts(self):\n"
                 "        for part in range(3):\n            with self.subTest(part=part):\n"
                 "                if part:\n                    self.skipTest('not here')\n")
        (self.folder / "test_parts.py").write_text(parts, encoding="utf-8")
        done = self.run_tests(runner)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("ok   test_parts (1 run, 2 subtests skipped)\n"
                      "1 tests run, 0 skipped, 2 subtests skipped, 0 file(s) failed\n", done.stdout)

    def test_no_address_for_releases_from_the_shell_reaches_a_test(self):
        runner = self.folder / "run.py"
        shutil.copy(Path(__file__).with_name("run.py"), runner)
        (self.folder / "test_url.py").write_text(
            "import os, unittest\n\n\nclass Url(unittest.TestCase):\n    def test_url(self):\n"
            "        self.assertEqual(os.environ['AGENT_VETO_RELEASES_URL'], ' ')\n", encoding="utf-8")
        with mock.patch.dict(os.environ, AGENT_VETO_RELEASES_URL="https://veto.invalid/veto.git"):
            done = self.run_tests(runner)
            code = "import os, helpers; print(repr(os.environ['AGENT_VETO_RELEASES_URL']))"  # one file on its own
            alone = subprocess.run([sys.executable, "-B", "-c", code], cwd=Path(__file__).parent,
                                   capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(alone.stdout, "' '\n", alone.stderr)

    def test_fast_leaves_out_the_slow_files_unless_they_are_named(self):
        runner = self.folder / "run.py"
        shutil.copy(Path(__file__).with_name("run.py"), runner)
        passes = "import unittest\n\n\nclass Some(unittest.TestCase):\n    def test_one(self):\n        pass\n"
        quick, slow = self.folder / "test_quick.py", self.folder / "test_power_cut.py"  # one that run.py names
        quick.write_text(passes, encoding="utf-8")
        slow.write_text(passes.replace("pass", "self.fail('slow')"), encoding="utf-8")
        done = self.run_tests(runner, "--fast")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("ok   test_quick (1 run)\n--fast left out 1 slow file(s): without it every test runs\n"
                      "1 tests run, 0 skipped, 0 file(s) failed\n", done.stdout)
        self.assertNotIn("test_power_cut", done.stdout)
        done = self.run_tests(runner, "--fast", "test_power_cut.py")  # named, it runs
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("FAIL test_power_cut (1 run)", done.stdout)
        self.assertNotIn("left out", done.stdout)
        quick.write_text(passes.replace("pass", "self.fail('broken')"), encoding="utf-8")
        done = self.run_tests(runner, "--fast")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("FAIL test_quick (1 run)", done.stdout)
        quick.unlink()  # nothing but slow files: no test ran
        done = self.run_tests(runner, "--fast")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("FAIL no test ran\n0 tests run, 0 skipped, 0 file(s) failed\n", done.stdout)

    def test_the_slow_files_that_it_names_are_there(self):
        import run

        self.assertEqual(len(run.SLOW), len(set(run.SLOW)))
        self.assertLessEqual(set(run.SLOW), {path.stem for path in Path(__file__).parent.glob("test_*.py")})

    def test_on_windows_no_more_than_four_files_run_at_once_and_each_is_told(self):
        import run

        told = {"VETO_TEST_OUTER_PARALLEL": "1"}
        self.assertEqual(run.side_by_side(33, True, 16), (4, told))
        self.assertEqual(run.side_by_side(33, True, 2), (2, told))
        self.assertEqual(run.side_by_side(33, True, None), (4, told))
        self.assertEqual(run.side_by_side(1, True, 16), (4, {}))  # a file alone has nobody beside it
        self.assertEqual(run.side_by_side(33, False, 16), (33, {}))
        self.assertEqual(run.side_by_side(33, True, 32, 16), (16, told))  # --jobs
        self.assertEqual(run.side_by_side(33, True, 32, 1), (1, {}))
        self.assertEqual(run.side_by_side(33, False, 32, 3), (3, {}))
        runner = self.folder / "run.py"  # and the files get what they are told
        shutil.copy(Path(__file__).with_name("run.py"), runner)
        check = ("import os, unittest\n\n\nclass Told(unittest.TestCase):\n    def test_told(self):\n"
                 "        self.assertEqual(os.environ.get('VETO_TEST_OUTER_PARALLEL'), %r)\n"
                 % ("1" if helpers.WINDOWS else None))
        for name in ("test_first.py", "test_second.py"):
            (self.folder / name).write_text(check, encoding="utf-8")
        with mock.patch.dict(os.environ):
            os.environ.pop("VETO_TEST_OUTER_PARALLEL", None)  # as this test may have been told itself
            done = self.run_tests(runner)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        done = self.run_tests(runner, "--jobs", "0")
        self.assertEqual((done.returncode, done.stdout), (2, ""), done.stderr)
        self.assertIn("--jobs needs a number from 1", done.stderr)

    def test_a_git_that_cannot_be_run_stops_it(self):
        if helpers.WINDOWS:
            self.refused("not a program\n", 0o755)  # named git.exe
            return
        self.refused("#!/bin/sh\necho git version 9.9.9\n", 0o644)  # not executable
        self.refused("#!/no/such/interpreter\n", 0o755)
        self.refused("#!/bin/sh\nexit 1\n", 0o755)


FAKE_MODULE = """
from vetolib.repo import Attention

def run(repo, args):
    what = getattr(args, "branches", None) or [getattr(args, "version", "ok")]
    print(args.command, repo.base, sorted((k, v) for k, v in vars(args).items() if k != "repository"))
    if what[0] == "crash":
        raise RuntimeError("something nobody expected")
    if what[0] == "attention":
        raise Attention("the owner has to answer")
    return {"ok": 0, "back": 1, "nothing": None, "seven": 7}[what[0]]
"""


class CommandLine(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.skill = self.folder / "skill copy"
        shutil.copytree(helpers.SKILL, self.skill, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("install", "merge", "allow", "look", "start", "release", "status"):
            (self.skill / "scripts" / "vetolib" / (name + ".py")).write_text(FAKE_MODULE, encoding="utf-8")

    def test_exit_codes(self):
        # An error that nobody foresaw leaves the repository in safe mode: a new one for each.
        for what, code, said in (("ok", 0, ""), ("back", 1, ""), ("attention", 2, "the owner has to answer"),
                                 ("crash", 2, "did not foresee (RuntimeError: something nobody expected)"),
                                 ("nothing", 2, "returned None"), ("seven", 2, "returned 7")):
            done = self.project().veto("merge", what, skill=self.skill)
            self.assertEqual(done.returncode, code, what + done.stderr)
            self.assertIn(said, done.stderr)
        # look, start and release change things too: an error that nobody foresaw shuts the door.
        for args in (("look", "plan", "crash"), ("start", "crash", "--said", "yes"), ("release", "crash")):
            project = self.project()
            done = project.veto(*args, skill=self.skill)
            self.assertEqual(done.returncode, 2, done.stderr)
            self.assertIn("did not foresee (RuntimeError: something nobody expected)", done.stderr)
            self.assertTrue((project.root / ".git/agent-veto/safe-mode.json").exists(), args)

    def test_each_command_reaches_its_module(self):
        project = self.project()
        for args, seen in ((("init",), "('yes', False)"), (("uninstall", "--yes"), "('yes', True)"),
                           (("status",), "status main"), (("merge",), "('branches', [])"),
                           (("allow", "--said", "yes"), "('branch', None)"),
                           (("allow", "--said", "yes", "--outside"), "('outside', True)"),
                           (("allow", "login", "--item", "7"), "('item', '7'), ('outside', False), ('said', None)"),
                           (("look", "plan", "ok"), "('feature', []), ('name', None), ('next', False), "
                                                    "('version', 'ok'), ('what', 'plan')"),
                           (("look", "code", "ok", "--feature", "a=x", "--feature", "b=y", "--next", "--name", "n"),
                            "('feature', ['a=x', 'b=y']), ('name', 'n'), ('next', True), ('version', 'ok'), "
                            "('what', 'code')"),
                           (("start", "ok", "--said", "yes", "--no-look"),
                            "('item', None), ('no_look', True), ('said', 'yes'), ('version', 'ok')"),
                           (("release", "ok"), "('item', None), ('no_look', False), ('said', None)")):
            done = self.project().veto("-C", project.root, *args, skill=self.skill)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn(seen, done.stdout)

    def test_wrong_arguments_are_exit_2(self):
        project = self.project()
        for args in ((), ("allow",), ("allow", "--item", "1", "--said", "x"), ("merge", "--yes"),
                     ("look", "plan"), ("look", "tests", "v1"), ("start", "v1"), ("start", "--said", "x"),
                     ("start", "v1", "--item", "1", "--said", "x"), ("start", "v1", "--sai", "x"),
                     ("release",), ("release", "v1", "--item", "1", "--said", "x")):
            self.assertEqual(project.veto(*args, skill=self.skill).returncode, 2, args)

    def test_every_command_but_init_and_uninstall_checks_the_door_first(self):
        project = self.project(door=False)
        for args in (("status",), ("merge",), ("allow", "--said", "x"), ("look", "plan", "ok"),
                     ("start", "ok", "--said", "x"), ("release", "ok")):
            done = project.veto(*args, skill=self.skill)
            self.assertEqual((done.returncode, done.stdout), (2, ""))
            self.assertIn("veto init", done.stderr)
        for args in (("init",), ("uninstall",)):
            self.assertEqual(project.veto(*args, skill=self.skill).returncode, 0)
        project = self.project()
        hook = project.root / ".git" / "hooks" / "reference-transaction"
        hook.unlink()
        self.assertEqual(project.veto("status", skill=self.skill).returncode, 0)
        self.assertTrue(hook.exists())

    def test_nothing_is_left_behind(self):
        project = self.project()
        env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
        done = subprocess.run([sys.executable, str(self.skill / "scripts" / "veto.py"), "status"],
                              cwd=project.root, env=env, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(list(self.skill.rglob("__pycache__")), [])
        self.assertEqual(project.git("status", "--porcelain", "--ignored"), "")

    def test_old_git_is_exit_2(self):
        project = self.project()
        fake = self.folder / "old"
        fake.mkdir()
        program(fake, "git", 'import sys\n\nif sys.argv[1:2] == ["version"]:\n    print("git version 2.28.0")\n')
        with mock.patch.dict(os.environ, {"PATH": "%s%s%s" % (fake, os.pathsep, os.environ["PATH"])}):
            done = project.veto("status", skill=self.skill)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("Git 2.29 or newer", done.stderr)

    def test_old_python_is_told_so(self):
        code = ("import runpy, sys; sys.version_info = (3, 10, 4); "
                "runpy.run_path(sys.argv[1], run_name='__main__')")
        done = subprocess.run([sys.executable, "-c", code, str(helpers.SKILL / "scripts" / "veto.py"), "status"],
                              capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 2)
        self.assertEqual(done.stderr, "veto needs Python 3.11 or newer, and this is Python 3.10.\n")


if __name__ == "__main__":
    unittest.main()
