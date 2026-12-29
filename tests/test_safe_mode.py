"""Safe mode (handbook 4.8): vetolib/safe_mode.py, vetolib/updates.py and what the commands do with them.

Updates are asked of local repositories. fault.py puts errors that nobody foresaw into the real veto.
"""

import contextlib
import errno
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers
import merge_helpers
import vetolib
from merge_helpers import good, waiting
from stand_ins import FakeOrca, program, quiet, said, snapshot
from vetolib import safe_mode, updates
from vetolib import door
from vetolib.repo import Attention, GitError, Unforeseen

FAULT = Path(__file__).with_name("fault.py")

FULL = OSError(errno.ENOSPC, "No space left on device")

# Stand-ins for git. NOTE_ALL writes to the file SEEN its arguments and the names of the variables that it got,
# with the values of only those that veto sets for this question: any other may be a secret of whoever runs the
# tests. NOTE_ASKED also names a release, as git does, with a line that ends in LF alone on Windows too.
NOTE_ALL = """
import os, sys

SET_BY_VETO = ("HOME", "XDG_CONFIG_HOME", "GIT_DIR", "GIT_TERMINAL_PROMPT", "GIT_CONFIG_NOSYSTEM")
with open(SEEN, "w", encoding="utf-8", errors="replace") as seen:
    seen.write("args: " + " ".join(sys.argv[1:]) + "\\n")
    for name, value in os.environ.items():
        seen.write(("%s=%s" % (name, value) if name in SET_BY_VETO else name) + "\\n")
"""
NOTE_ASKED = """
import sys

with open(SEEN, "w", encoding="utf-8") as seen:
    seen.write("args: " + " ".join(sys.argv[1:]) + "\\n")
sys.stdout.buffer.write(b"refs/tags/v99.0.0\\n")
"""


def fault(text="lost: the key"):
    """An error with a traceback, as veto would catch it."""
    try:
        raise KeyError(text)
    except KeyError as error:
        return error


class Case(helpers.TestCase):
    def marker(self, project):
        return project.root / ".git/agent-veto/safe-mode.json"

    def enter(self, project, command="merge", error=None):
        return safe_mode.enter(project.repo(), command, error or fault())

    def message(self, project, safe=None):
        repo = project.repo()
        return safe_mode.message(repo, safe or safe_mode.current(repo))


class Entering(Case):
    def test_it_writes_the_file_and_the_details(self):
        project = self.project()
        project.configure()
        self.assertIsNone(safe_mode.current(project.repo()))
        safe = self.enter(project)
        stored = json.loads(self.marker(project).read_text(encoding="utf-8"))
        self.assertEqual(sorted(stored), ["at", "command", "error", "log", "version"])
        self.assertEqual((stored["command"], stored["version"]), ("merge", vetolib.VERSION))
        self.assertEqual(stored["error"], "veto merge stopped on an error that it did not foresee "
                                          "(KeyError: 'lost: the key').")
        self.assertEqual(safe_mode.current(project.repo()), safe)
        self.assertTrue(safe.shut)
        log = Path(safe.log)
        self.assertEqual(log.parent, project.root / ".shared_agent/logs")
        details = log.read_text(encoding="utf-8")
        for part in ("Traceback", "raise KeyError(text)", "veto: " + vetolib.VERSION, "git: git version",
                     "python: 3.", "system: ", "command line: "):
            self.assertIn(part, details)

    def test_without_a_shared_folder_nothing_is_made_in_the_project(self):
        project = self.project()
        safe = self.enter(project, "init")
        self.assertEqual(Path(safe.log).parent, project.root / ".git/agent-veto")
        self.assertFalse((project.root / ".shared_agent").exists())

    def test_the_first_reason_stays_and_the_next_is_added_to_its_log(self):
        project = self.project()
        first = self.enter(project)
        written = self.marker(project).read_bytes()
        second = self.enter(project, "allow", Unforeseen("Git reported success, but main is elsewhere"))
        self.assertEqual(self.marker(project).read_bytes(), written)
        self.assertEqual(second[:5], first[:5])
        self.assertEqual(second.again, "veto allow did not get the result it should have: "
                                       "Git reported success, but main is elsewhere.")
        details = Path(first.log).read_text(encoding="utf-8")
        self.assertIn("KeyError", details)
        self.assertIn("Unforeseen: Git reported success", details)
        self.assertIn("Just now it happened again", self.message(project, second))

    def test_a_full_disk_still_shuts_the_door(self):
        project = self.project()
        with mock.patch.object(safe_mode, "replace_file", side_effect=FULL), \
                mock.patch.object(safe_mode, "open", create=True, side_effect=FULL):
            safe = self.enter(project)
        self.assertEqual((safe.shut, safe.log), (True, None))
        self.assertEqual(self.marker(project).read_bytes(), b"")
        self.assertIsNotNone(safe_mode.current(project.repo()))
        said = self.message(project, safe)
        self.assertIn("KeyError", said)
        self.assertIn("There is no log", said)
        self.assertIn("The door is shut", said)

    def test_when_nothing_can_be_written_it_says_so_and_does_not_fail(self):
        project = self.project()
        with mock.patch.object(safe_mode, "replace_file", side_effect=FULL), \
                mock.patch.object(safe_mode, "open", create=True, side_effect=FULL), \
                mock.patch.object(Path, "touch", side_effect=FULL):
            safe = self.enter(project)
        self.assertFalse(safe.shut)
        said = self.message(project, safe)
        self.assertIn("The door is NOT shut", said)
        self.assertIn("veto init --yes --said", said)

    def test_the_door_is_shut_first_and_a_log_that_cannot_be_noted_changes_nothing(self):
        project = self.project()
        real, stored = safe_mode.replace_file, []

        def only_once(*args):
            stored.append(args)
            if len(stored) > 1:
                raise FULL
            real(*args)

        def details(*args):
            self.assertIsNotNone(safe_mode.current(project.repo()))
            return "the details\n"

        with mock.patch.object(safe_mode, "replace_file", side_effect=only_once), \
                mock.patch.object(safe_mode, "_details", side_effect=details):
            safe = self.enter(project)
        self.assertEqual((safe.shut, len(stored)), (True, 2))
        self.assertEqual(Path(safe.log).read_text(encoding="utf-8"), "the details\n")
        self.assertIsNone(safe_mode.current(project.repo()).log)

    def test_a_file_that_cannot_be_read_counts(self):
        project = self.project()
        for content in (b"", b"{half", b"[1]", b"\xff"):
            self.marker(project).parent.mkdir(exist_ok=True)
            self.marker(project).write_bytes(content)
            safe = safe_mode.current(project.repo())
            self.assertEqual(safe[:5], (None,) * 5, content)
        self.assertIn("cannot be read", self.message(project))

    def test_which_errors_lead_into_it(self):
        for error in (Attention("x"), GitError(("x",), 1, ""), KeyboardInterrupt(), BrokenPipeError(),
                      SystemExit(2)):
            self.assertFalse(safe_mode.unforeseen(error), error)
        for error in (Unforeseen("x"), KeyError("x"), OSError(errno.ENOSPC, "x"), MemoryError(),
                      RecursionError()):
            self.assertTrue(safe_mode.unforeseen(error), error)


class Message(Case):
    def test_it_tells_the_owner_what_they_need(self):
        project = self.project()
        self.enter(project)
        said = self.message(project)
        self.assertRegex(said, r"^veto is in safe mode since \d{4}-\d\d-\d\d \d\d:\d\d UTC\. veto merge ")
        for part in ("main is at %s, which is where veto's record says" % project.rev()[:12],
                     "The door is shut", "no published place", "Tell the owner now",
                     "veto init --yes --said", "--item", "git config --unset agent-veto.base"):
            self.assertIn(part, said)
        for part in ("Traceback", 'File "'):
            self.assertNotIn(part, said)

    def test_main_that_does_not_match_the_record(self):
        project = self.project()
        was = project.rev()
        project.work("login", {"a.txt": "a\n"})
        project.unguarded("merge", "--quiet", "--ff-only", "login")
        self.enter(project)
        self.assertIn("main is at %s, but veto's record says it should be at %s. The two do not match."
                      % (project.rev()[:12], was[:12]), self.message(project))

    def test_a_move_that_was_approved_and_not_written_down(self):
        project = self.project()
        was = project.rev()
        project.work("login", {"a.txt": "a\n"})
        project.state().approve(was, project.rev("login"))
        project.git("merge", "--quiet", "--ff-only", "login")
        self.enter(project)
        self.assertIn("The door allowed that move", self.message(project))

    def test_without_the_hook_it_does_not_claim_that_the_door_is_shut(self):
        project = self.project()
        (project.root / ".git/hooks/reference-transaction").unlink()
        self.enter(project)
        said = self.message(project)
        self.assertNotIn("The door is shut", said)
        self.assertIn("not fully in place", said)

    def test_before_veto_is_installed(self):
        project = self.project(door=False)
        self.enter(project, "init")
        self.assertIn("No main branch is set", self.message(project))


class Leaving(Case):
    def test_the_entry_for_the_record_and_the_end(self):
        project = self.project()
        safe = self.enter(project)
        self.assertEqual(safe_mode.entry(project.repo(), safe),
                         {"since": safe.at, "command": "merge", "error": safe.error, "log": safe.log,
                          "version": vetolib.VERSION})
        safe_mode.leave(project.repo())
        self.assertIsNone(safe_mode.current(project.repo()))
        safe_mode.leave(project.repo())  # gone already: nothing to do
        self.assertTrue(Path(safe.log).exists())

    def test_a_file_that_cannot_be_read_is_told_apart_by_when_it_was_written(self):
        project = self.project()
        self.marker(project).parent.mkdir(exist_ok=True)
        self.marker(project).write_bytes(b"")
        os.utime(self.marker(project), (0, 0))
        repo = project.repo()
        self.assertEqual(safe_mode.entry(repo, safe_mode.current(repo))["since"], "1970-01-01T00:00:00.000000Z")


class Updates(helpers.TestCase):
    def releases(self, *tags):
        """A local repository that stands for the published address."""
        project = self.project(door=False)
        for tag in tags:
            project.git("tag", "-a", "-m", tag, tag)  # annotated, as releases are
        return str(project.root)

    @contextlib.contextmanager
    def published(self):
        """Without AGENT_VETO_RELEASES_URL, which helpers.py set: the address in the code counts."""
        with mock.patch.dict(os.environ):
            os.environ.pop("AGENT_VETO_RELEASES_URL", None)
            yield

    def advice(self, url):
        with mock.patch.object(vetolib, "RELEASES_URL", url), self.published():
            return updates.advice()

    def test_a_newer_version_is_recommended(self):
        url = self.releases("v0.1.0", "v0.2.0", "v0.10.1", "v0.9.0")
        said = self.advice(url)
        self.assertIn("veto 0.10.1 is out", said)
        self.assertIn("Updating first is recommended", said)

    def test_pre_releases_and_other_tags_do_not_count(self):
        said = self.advice(self.releases("v0.1.0", "v0.0.9", "v9.0.0-rc1", "v1", "2.0.0", "release/v3.0.0"))
        self.assertEqual(said, "veto %s is the newest version; there is no update." % vetolib.VERSION)

    def test_an_address_that_cannot_be_read(self):
        self.assertIn("could not check for updates", self.advice(str(self.folder / "nothing")))

    def test_no_published_place_yet(self):
        self.assertIn("no published place", self.advice(""))

    def fake_git(self, code):
        """A `git` first on PATH that runs the Python `code`."""
        folder = self.folder / "bin"
        folder.mkdir()
        program(folder, "git", code)
        return mock.patch.dict(os.environ, PATH=str(folder) + os.pathsep + os.environ["PATH"])

    def test_no_answer_in_time_is_given_up_with_everything_it_started(self):
        began = time.monotonic()
        # The sleeping child holds the output open, as git's https helper would.
        child = "import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        with self.fake_git(child), mock.patch.object(updates, "TIMEOUT", 0.5):
            said = self.advice("https://veto.invalid/veto.git")
        self.assertIn("could not check for updates", said)
        self.assertLess(time.monotonic() - began, 10)

    def test_nothing_of_the_caller_reaches_git(self):
        seen = self.folder / "seen"
        with self.fake_git("SEEN = %r\n" % str(seen) + NOTE_ALL), \
                mock.patch.dict(os.environ, GIT_ASKPASS="ask", SSH_ASKPASS="ask", GIT_CONFIG_COUNT="0",
                                GIT_SSH_COMMAND="ssh"):
            self.advice("https://veto.invalid/veto.git")
        lines = seen.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "args: -c credential.helper= ls-remote --tags --refs "
                                   "https://veto.invalid/veto.git")
        names = {line.split("=")[0] for line in lines[1:]}
        self.assertFalse(names & {"GIT_ASKPASS", "SSH_ASKPASS", "GIT_CONFIG_COUNT", "GIT_SSH_COMMAND"})
        for line in ("HOME=" + os.devnull, "XDG_CONFIG_HOME=" + os.devnull, "GIT_DIR=" + os.devnull,
                     "GIT_TERMINAL_PROMPT=0", "GIT_CONFIG_NOSYSTEM=1"):
            self.assertIn(line, lines)

    def test_no_settings_of_git_can_send_the_question_elsewhere(self):
        url, elsewhere = self.releases("v99.0.0"), self.releases()
        key, value = "url.%s.insteadOf" % elsewhere, url
        inside = self.project(door=False)
        inside.git("config", key, value)
        home = self.folder / "home"
        home.mkdir()
        inside.git("config", "--file", home / ".gitconfig", key, value)
        parameters = shlex.quote("%s=%s" % (key, value))
        with mock.patch.dict(os.environ, HOME=str(home), GIT_CONFIG_PARAMETERS=parameters), \
                contextlib.chdir(inside.root):
            # Plain Git is sent to the other repository, which has no tags.
            self.assertEqual(inside.git("ls-remote", "--tags", url), "")
            self.assertIn("veto 99.0.0 is out", self.advice(url))

    def test_this_version_asks_the_address_that_releases_are_published_in(self):
        self.assertEqual((vetolib.VERSION, vetolib.RELEASES_URL),
                         ("0.5.0", "https://github.com/Jasper598/agent-veto.git"))
        seen = self.folder / "seen"
        # A git that only notes what it was asked: nothing goes online.
        with self.fake_git("SEEN = %r\n" % str(seen) + NOTE_ASKED), self.published():
            said = updates.advice()
        self.assertEqual(seen.read_text(encoding="utf-8"), "args: -c credential.helper= ls-remote --tags --refs %s\n"
                         % vetolib.RELEASES_URL)
        self.assertIn("veto 99.0.0 is out and this is veto 0.5.0", said)
        self.assertIn("It is at %s." % vetolib.RELEASES_URL, said)

    def test_the_environment_variable_takes_the_place_of_the_published_address(self):
        url = self.releases("v99.0.0")
        with mock.patch.object(vetolib, "RELEASES_URL", "https://veto.invalid/veto.git"), \
                mock.patch.dict(os.environ, AGENT_VETO_RELEASES_URL=" %s\n" % url):
            said = updates.advice()
        self.assertIn("veto 99.0.0 is out", said)
        self.assertIn("It is at %s." % url, said)

    def test_an_empty_environment_variable_means_that_there_is_no_published_place(self):
        for value in ("", " \n"):
            with mock.patch.dict(os.environ, AGENT_VETO_RELEASES_URL=value), \
                    mock.patch.object(updates, "_releases") as asked:
                self.assertEqual(updates.advice(), "There is no published place to look for updates yet. "
                                                   "This is veto %s." % vetolib.VERSION)
            asked.assert_not_called()


class Commands(merge_helpers.ShopCase):
    """A shop with its tests, the door locked, and the branch "login" ready to go in."""

    def setUp(self):
        super().setUp()
        clis = self.folder / "model clis"
        clis.mkdir()
        for name in ("claude", "codex"):
            quiet(clis, name)
        patch = mock.patch.dict(os.environ, PATH=str(clis) + os.pathsep + os.environ["PATH"])
        patch.start()
        self.addCleanup(patch.stop)

    def scene(self):
        project = self.shop()
        project.work("login", good("login"))
        return project

    def veto(self, project, *args, code=0):
        done = project.veto(*args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def inject(self, project, *spoil, args, code=2):
        done = subprocess.run([sys.executable, str(FAULT), *spoil, "--", *args], cwd=project.root, encoding="utf-8",
                              errors="replace", capture_output=True, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def safe(self, project):
        return safe_mode.current(project.repo())

    def enter_now(self, project):
        return safe_mode.enter(project.repo(), "merge", fault())

    def kinds(self, project):
        return [entry["kind"] for entry in project.state().entries()]

    def end(self, project, *word):
        return self.veto(project, "init", "--yes", *(word or ("--said", "go on")))


class Entered(Commands):
    def check(self, project, out, main):
        """In safe mode, told in words, main at `main`, and no traceback anywhere but in the log."""
        for part in ("veto is in safe mode since", "Tell the owner now", "veto init --yes --said"):
            self.assertIn(part, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("Traceback", Path(self.safe(project).log).read_text(encoding="utf-8"))
        self.assertEqual(project.rev(), main)

    def test_merge_before_main_moves(self):
        for spoil in (("before", "vetolib.repo:Repo.fast_forward", "RuntimeError"),
                      ("instead", "vetolib.repo:Repo.fast_forward", "-")):  # "success", and main stayed
            project = self.scene()
            base = project.rev()
            self.check(project, self.inject(project, *spoil, args=["merge", "login"]), base)
            self.assertEqual(waiting(project), ["login"])

            # In it, nothing is even queued, and the command stops before it looks at the door.
            project.work("search", good("search"))
            hook = project.root / ".git/hooks/reference-transaction"
            hook.unlink()
            for args in (("merge", "search"), ("allow", "search", "--said", "go"), ("look", "plan", "v1"),
                         ("start", "v2", "--said", "go"), ("release", "v1")):
                self.assertIn("veto is in safe mode", self.veto(project, *args, code=2))
            self.assertEqual((waiting(project), hook.exists()), (["login"], False))
            self.assertEqual(self.kinds(project), ["init", "start"])

            self.assertIn("Waiting to go in (1): login", self.end(project))
            self.assertIsNone(self.safe(project))
            self.veto(project, "merge")
            self.assertEqual(project.git("show", "main:login.py"), "VALUE = 1")

    def test_merge_after_main_moved_and_before_it_was_written_down(self):
        project = self.scene()
        out = self.inject(project, "after", "vetolib.repo:Repo.fast_forward", "RuntimeError",
                          args=["merge", "login"])
        moved = project.rev()
        self.check(project, out, moved)
        self.assertEqual(project.git("show", "main:login.py"), "VALUE = 1")
        self.assertIn("The door allowed that move", out)
        self.assertEqual(self.kinds(project), ["init", "start"])
        self.end(project)
        self.assertEqual(self.kinds(project), ["init", "start", "in", "safe-mode"])
        self.veto(project, "merge")
        self.assertEqual((self.kinds(project).count("in"), waiting(project), project.rev()), (1, [], moved))

    def test_allow_before_main_moves(self):
        project = self.scene()
        base = project.rev()
        out = self.inject(project, "before", "vetolib.door:land", "RuntimeError",
                          args=["allow", "login", "--said", "go"])
        self.check(project, out, base)
        self.end(project)
        self.veto(project, "allow", "login", "--said", "go")

    def test_init_halfway_through_the_first_installation(self):
        project = self.project(door=False)
        project.work("login", {"a.txt": "a\n"})
        base = project.rev()
        out = self.inject(project, "after", "vetolib.door:install_hook", "RuntimeError", args=["init", "--yes"])
        self.check(project, out, base)
        self.assertIn("lock is not fully in place", out)
        self.assertFalse((project.root / ".shared_agent/logs").exists() and not self.safe(project).log)
        self.end(project)
        self.assertIsNone(self.safe(project))
        self.assertTrue(door.probe(project.repo()))

    def test_uninstall_halfway_through(self):
        project = self.scene()
        self.veto(project, "init", "--yes")
        project.state().hand_in("login", project.rev("login"))
        base = project.rev()
        out = self.inject(project, "after", "vetolib.install:_unset_base", "RuntimeError",
                          args=["uninstall", "--yes"])
        self.check(project, out, base)
        self.assertIn("Waiting to go in (1): login", self.end(project))
        self.veto(project, "merge")
        self.assertEqual(project.git("show", "main:login.py"), "VALUE = 1")

    def test_uninstall_works_in_safe_mode_and_ends_it(self):
        project = self.scene()
        self.enter_now(project)
        self.veto(project, "uninstall")
        self.assertIsNotNone(self.safe(project))
        self.veto(project, "uninstall", "--yes")
        self.assertFalse((project.root / ".git/agent-veto").exists())

    def test_a_merge_that_waited_for_the_lock_stops_too(self):
        project = self.scene()
        base = project.rev()
        with project.state().lock():
            process = self.start(project, "login")
            self.queued(process)
            self.enter_now(project)
        _, err = self.end_of(process)
        self.assertIn("veto is in safe mode", err)
        self.assertEqual((project.rev(), waiting(project), self.runs()), (base, ["login"], 0))

    def end_of(self, process):
        out, err = process.communicate(timeout=merge_helpers.WAIT)
        self.assertEqual(process.returncode, 2, out + err)
        return out, err

    def test_when_the_log_cannot_be_written_the_traceback_is_printed(self):
        project = self.scene()
        out = self.inject(project, "before", "vetolib.door:land", "RuntimeError",
                          "instead", "vetolib.safe_mode:_write_log", "-",
                          args=["allow", "login", "--said", "go"])
        self.assertIn("Traceback", out)
        self.assertIn("There is no log of the details", out)

    def test_when_safe_mode_itself_fails_both_errors_are_printed(self):
        for broken in ("vetolib.safe_mode:enter", "vetolib.safe_mode:message"):
            out = self.inject(self.scene(), "before", "vetolib.door:land", "RuntimeError",
                              "before", broken, "KeyError", args=["allow", "login", "--said", "go"])
            self.assertIn("RuntimeError: injected at land", out)
            self.assertIn("KeyError: 'injected at %s'" % broken.split(":")[1], out)

    def test_broken_files_of_veto_itself_blame_no_change(self):
        skill = self.folder / "broken skill"
        shutil.copytree(helpers.SKILL, skill, ignore=shutil.ignore_patterns("__pycache__"))
        with open(skill / "scripts/vetolib/merge.py", "a", encoding="utf-8") as file:
            file.write("(\n")
        done = self.scene().veto("merge", "login", skill=skill)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("veto itself is broken", done.stderr)


class SecondLook(Commands):
    def wait_for(self, path):
        deadline = time.monotonic() + merge_helpers.WAIT
        while not path.exists():
            self.assertLess(time.monotonic(), deadline, "veto did not get to %s" % path.name)
            time.sleep(0.01)

    def test_a_waiting_batch_finds_the_door_shut_while_the_details_are_collected(self):
        project = self.scene()
        project.work("search", good("search"))
        base = project.rev()
        go, collect = self.folder / "go", self.folder / "collect"
        first = subprocess.Popen(
            [sys.executable, str(FAULT), "before", "vetolib.repo:Repo.fast_forward", "RuntimeError",
             "hold", "vetolib.repo:Repo.fast_forward", str(go), "hold", "vetolib.safe_mode:_details",
             str(collect), "--", "merge", "login"], cwd=project.root, encoding="utf-8", errors="replace",
             stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(first.kill)
        self.wait_for(go.with_name("go.reached"))  # in the middle of its batch, holding the lock
        second = self.start(project, "search")
        self.queued(second)
        go.touch()
        self.wait_for(collect.with_name("collect.reached"))
        out, err = second.communicate(timeout=merge_helpers.WAIT)
        self.assertEqual((second.returncode, project.rev()), (2, base), out + err)
        self.assertIn("veto is in safe mode", err)
        collect.touch()
        out, err = first.communicate(timeout=merge_helpers.WAIT)
        self.assertEqual(first.returncode, 2, out + err)

    def refused(self, project, *parts):
        """The owner's word does not end safe mode, and what is said has `parts` in it."""
        out = self.veto(project, "init", "--yes", "--said", "go on", code=2)
        for part in ("veto is still in safe mode.", *parts):
            self.assertIn(part, out)
        self.assertIsNotNone(self.safe(project))
        return out

    def test_a_record_that_is_lost_is_not_made_up(self):
        for command, lost in (("merge", None), ("merge", ""), ("merge", '{"kind": "back"}\n'),
                              ("init", None), ("uninstall", "")):
            project = self.scene()
            record = project.root / ".git/agent-veto/log.jsonl"
            if command == "init":  # not the first installation: something has been let in here
                project.state().approve("1" * 40, "2" * 40)
            safe_mode.enter(project.repo(), command, fault())
            record.unlink()
            if lost is not None:
                record.write_text(lost, encoding="utf-8")
            project.unguarded("commit", "--quiet", "--allow-empty", "-m", "slipped in")
            self.refused(project, "the record in", "main is at %s" % project.rev()[:12], "slipped in",
                         "veto uninstall --yes", "veto init --yes")
            self.assertEqual(record.read_text(encoding="utf-8") if record.exists() else None, lost)

        # What the message says to do, once the owner has looked.
        self.veto(project, "uninstall", "--yes")
        self.veto(project, "init", "--yes")
        self.assertEqual([(e["kind"], e["main"]) for e in project.state().entries()], [("init", project.rev())])

    def test_settings_that_are_lost_are_not_made_up(self):
        project = self.scene()
        settings = project.root / ".shared_agent/config.toml"
        self.enter_now(project)
        settings.unlink()
        self.refused(project, "there is no .shared_agent/config.toml", "Restore")
        self.assertFalse(settings.exists())

    def test_a_first_installation_that_failed_early_needs_neither(self):
        project = self.project(door=False)
        self.inject(project, "after", "vetolib.install:_record", "RuntimeError", args=["init", "--yes"])
        self.assertFalse((project.root / ".shared_agent/config.toml").exists())
        self.end(project)
        self.assertEqual(self.kinds(project), ["init", "safe-mode"])

    def odd_queue(self, project):
        """login waits; "bad" was sent back and is still queued; the commit of "lost" is gone."""
        project.state().hand_in("login", project.rev("login"))
        bad = project.work("bad", merge_helpers.BROKEN)
        project.state().hand_in("bad", bad)
        project.state().append("back", branch="bad", commit=bad, why="tests", detail=[], log=None)
        project.git("branch", "lost")
        project.state().hand_in("lost", "1" * 40)

    def test_who_still_waits_is_counted_one_way(self):
        project = self.scene()
        self.veto(project, "init", "--yes")
        self.odd_queue(project)
        self.enter_now(project)
        gone = "lost at 111111111111"
        out = self.veto(project, "status", code=2)
        self.assertIn("waiting to go in (1):", out)
        self.assertIn(gone, out)
        out = self.end(project)
        self.assertIn("veto has left safe mode. Waiting to go in (1): login. Run veto status to see what is next.",
                      out)
        self.assertIn(gone, out)
        out = self.veto(project, "uninstall")
        listed = out.split("Uninstalling would:")[0]
        self.assertIn("login at", listed)
        self.assertNotIn("bad at", listed)
        self.assertIn(gone, listed)
        out = self.veto(project, "merge", code=1)
        self.assertIn("lost: sent back: withdrawn, its commit is not in the repository any more", out)
        self.assertEqual(project.git("show", "main:login.py"), "VALUE = 1")
        self.assertEqual(waiting(project), [])

    def test_the_preview_says_what_was_checked_about_the_door(self):
        project = self.scene()
        self.enter_now(project)
        self.assertIn("The door is shut", self.veto(project, "init"))
        (project.root / ".git/hooks/reference-transaction").unlink()
        out = self.veto(project, "init")
        self.assertNotIn("nothing goes into", out)
        self.assertIn("not fully in place", out)

    def test_an_uninstall_that_stopped_halfway_says_that_the_door_may_be_gone(self):
        project = self.scene()
        self.veto(project, "init", "--yes")
        out = self.inject(project, "after", "vetolib.install:_unset_base", "RuntimeError",
                          args=["uninstall", "--yes"])
        for text in (out, self.veto(project, "status", code=2)):
            self.assertIn("the door may be gone", text)
            self.assertIn("veto uninstall --yes finishes", text)

        # And back again, with main moved in the meantime: its name, and no offer to claim.
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "outside")
        out = self.refused(project, "main has to be moved back", "outside")
        self.assertNotIn("claim", out)
        self.assertNotIn("None", out)

    def test_before_the_repository_is_known_it_says_that_no_door_was_shut(self):
        project = self.scene()
        out = self.inject(project, "before", "vetolib.repo:Repo._check_version", "RuntimeError", args=["merge"])
        self.assertIn("shut no door", out)
        self.assertIn("Tell the owner", out)

    def test_in_safe_mode_commits_from_outside_are_listed_and_not_offered_to_be_claimed(self):
        project = self.scene()
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "from elsewhere")
        self.enter_now(project)
        out = self.veto(project, "status", code=2)
        self.assertIn("main moved outside the door", out)
        self.assertIn("%s from elsewhere" % project.rev()[:12], out)
        for part in ("claim", "veto allow --outside"):
            self.assertNotIn(part, out)

    def test_the_settings_are_hidden_from_git_as_soon_as_they_are_there(self):
        project = self.project(door=False)
        self.inject(project, "after", "vetolib.config:load", "RuntimeError", args=["init", "--yes"])
        self.assertTrue((project.root / ".shared_agent/config.toml").exists())
        self.assertEqual(project.git("status", "--porcelain", "--untracked-files=all"), "")

    def test_uninstall_goes_on_when_the_queue_or_the_record_cannot_be_read(self):
        for spoil in (lambda p: next((p.root / ".git/agent-veto/queue").glob("[!.]*")).write_text("{half",
                                                                                                  encoding="utf-8"),
                      lambda p: p.write(".git/agent-veto/log.jsonl", "[1]\n")):
            project = self.scene()
            self.veto(project, "init", "--yes")
            project.state().hand_in("login", project.rev("login"))
            spoil(project)
            self.assertIn("cannot be read", self.veto(project, "uninstall"))
            self.assertIn("cannot be read", self.veto(project, "uninstall", "--yes"))
            self.assertFalse((project.root / ".git/agent-veto").exists())
            self.assertIsNone(project.repo().base)

    def test_what_a_refused_merge_leaves_waits_until_safe_mode_has_ended(self):
        project = self.scene()
        base = project.rev()
        self.enter_now(project)
        done = project.git("merge", "--quiet", "--ff-only", "login", check=False)
        self.assertIn("(from %s to %s)" % (base, project.rev("login")), done.stderr)
        steps = self.veto(project, "status", code=2).split("\nnext:")[1]
        self.assertIn("after safe mode has ended", steps)
        self.assertNotIn("read-tree", steps)
        self.end(project)
        self.assertIn("read-tree -m -u %s %s" % (project.rev("login"), base), self.veto(project, "status"))


class NotEntered(Commands):
    def test_ctrl_c_is_foreseen(self):
        project = self.scene()
        self.inject(project, "before", "vetolib.door:land", "KeyboardInterrupt",
                    args=["allow", "login", "--said", "go"])
        self.inject(project, "after", "vetolib.install:_record_position", "KeyboardInterrupt", args=["init", "--yes"])
        self.assertIsNone(self.safe(project))

    def test_output_that_nobody_reads(self):
        """`veto status | head -1`: the reader is gone before veto is done."""
        project = self.scene()
        for args in (("status",), ("merge", "login")):
            for both in (False, True):  # also with 2>&1
                process = subprocess.Popen(
                    [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), *args], cwd=project.root,
                    encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT if both else subprocess.PIPE)
                process.stdout.close()
                err = "" if both else process.stderr.read()
                self.assertIn(process.wait(), (0, 2), err)
                if not both:
                    process.stderr.close()
                    self.assertNotIn("Traceback", err)
                    self.assertNotIn("Exception ignored", err)
                self.assertIsNone(self.safe(project))

    def test_a_command_that_only_looks_writes_nothing(self):
        project = self.scene()
        self.veto(project, "init", "--yes")

        def everything():
            return snapshot(project.root, skip=("objects", "lock", "index"))

        before = everything()
        for where, args in (("vetolib.status:_show_main", ["status"]), ("vetolib.install:_show", ["init"]),
                            ("vetolib.install:_removals", ["uninstall"])):
            out = self.inject(project, "before", where, "RuntimeError", args=args)
            self.assertIn("RuntimeError: injected", out)
            self.assertIn("no published place", out)
            self.assertEqual(everything(), before, args)
        # And where veto does not even get to know the repository.
        out = self.inject(project, "before", "vetolib.repo:Repo._check_version", "RuntimeError", args=["merge"])
        self.assertIn("no published place", out)
        self.assertEqual(everything(), before)


class Ending(Commands):
    def stays(self, project, said_why, *word):
        out = self.veto(project, "init", "--yes", *(word or ("--said", "go on")), code=2)
        self.assertIn("veto is still in safe mode.", out)
        self.assertIn(said_why, out)
        self.assertIsNotNone(self.safe(project))
        self.assertNotIn("safe-mode", self.kinds(project))

    def test_not_without_the_owners_word(self):
        project = self.scene()
        self.enter_now(project)
        before = snapshot(project.root, skip=("objects",))
        self.assertIn("veto is in safe mode since", self.veto(project, "init", "--yes", code=2))
        self.assertIn("Without --yes nothing is done", self.veto(project, "init", "--said", "go", code=2))
        out = self.veto(project, "init")
        self.assertTrue(out.startswith("veto is in safe mode"), out)
        self.assertIn("  main branch: main", out)
        self.assertEqual(snapshot(project.root, skip=("objects",)), before)
        self.veto(project, "init", "--yes", "--said", "a", "--item", "1", code=2)

    def test_the_words_are_for_safe_mode_only(self):
        project = self.scene()
        before = snapshot(project.root, skip=("objects", "lock"))
        self.assertIn("veto is not in safe mode", self.veto(project, "init", "--yes", "--said", "go", code=2))
        self.assertEqual(snapshot(project.root, skip=("objects", "lock")), before)

    def test_an_answer_works_once_for_allow_and_for_safe_mode(self):
        FakeOrca(self).events(said("go on", answers=None))  # item n: the answer n:e2
        project = self.scene()
        self.veto(project, "allow", "login", "--item", "7")
        self.enter_now(project)
        self.stays(project, "the answer 7:e2 was already used", "--item", "7")
        self.end(project, "--item", "8")
        self.assertEqual(project.state().entries()[-1]["answer"], "8:e2")
        self.assertIn("by this very answer already", self.end(project, "--item", "8"))
        self.assertEqual(self.kinds(project).count("safe-mode"), 1)
        project.work("search", good("search"))
        self.assertIn("the answer 8:e2 was already used", self.veto(project, "allow", "search", "--item", "8",
                                                                   code=2))
        self.enter_now(project)
        self.stays_in = self.veto(project, "init", "--yes", "--item", "8", code=2)
        self.assertIn("the answer 8:e2 was already used", self.stays_in)

    def test_what_has_to_be_in_order(self):
        def open_door(project):
            (self.folder / "shared hooks").mkdir(exist_ok=True)
            project.git("config", "core.hooksPath", self.folder / "shared hooks")

        def queue(project):
            project.state().hand_in("login", project.rev("login"))
            next((project.root / ".git/agent-veto/queue").glob("[!.]*")).write_text("{half", encoding="utf-8")

        for spoil, why in (
                (open_door, "the door is not locked"),
                (lambda p: p.write(".shared_agent/config.toml", "base = \n"), "config.toml"),
                (lambda p: p.write(".git/agent-veto/log.jsonl", "garbage\n"), "the record in"),
                (lambda p: p.write(".git/agent-veto/log.jsonl", '[1]\n{"kind": "init"}\n'), "the record in"),
                (queue, "the queue in")):
            project = self.scene()
            self.enter_now(project)
            spoil(project)
            out = self.veto(project, "init", "--yes", "--said", "go on", code=2)
            self.assertIn("veto is still in safe mode.", out)
            self.assertIn(why, out)
            self.assertIsNotNone(self.safe(project))
            self.assertNotIn(b'"safe-mode"', (project.root / ".git/agent-veto/log.jsonl").read_bytes())

    def test_main_moved_outside_the_door_is_moved_back_first(self):
        project = self.scene()
        was = project.rev()
        project.unguarded("commit", "--quiet", "--allow-empty", "-m", "outside")
        self.enter_now(project)
        self.stays(project, "veto allow does not run in safe mode")

        out = self.veto(project, "status", code=2)
        self.assertTrue(out.startswith("veto is in safe mode since"), out)
        steps = out.split("\nnext:")[1]
        self.assertIn("Tell the owner", steps)
        self.assertNotIn("veto merge", steps)
        self.assertNotIn("veto allow --outside", steps)
        commands = "\n".join(line.strip() for line in steps.splitlines() if line.strip().startswith("git "))
        # sh, or cmd.exe on Windows, where the chain is printed as one line.
        subprocess.run(commands.replace(" && \\\n", " && "), shell=True, check=True, capture_output=True)
        self.assertEqual(project.rev(), was)
        self.end(project)

    def test_status_in_safe_mode_tells_first_and_asks_for_nothing_else(self):
        project = self.scene()
        project.state().hand_in("login", project.rev("login"))
        self.enter_now(project)
        out = self.veto(project, "status", code=2)
        self.assertTrue(out.startswith("veto is in safe mode since"), out)
        self.assertIn("door: locked", out)
        self.assertIn("waiting to go in (1):", out)
        self.assertNotIn("Run veto merge", out)


if __name__ == "__main__":
    unittest.main()
