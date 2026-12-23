"""vetolib/safe_mode.py and vetolib/updates.py (handbook 4.8). Updates are asked of local repositories."""

import contextlib
import errno
import json
import os
import shlex
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers
import vetolib
from vetolib import safe_mode, updates
from vetolib.repo import Attention, GitError, Unforeseen

FULL = OSError(errno.ENOSPC, "No space left on device")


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
        stored = json.loads(self.marker(project).read_text())
        self.assertEqual(sorted(stored), ["at", "command", "error", "log", "version"])
        self.assertEqual((stored["command"], stored["version"]), ("merge", vetolib.VERSION))
        self.assertEqual(stored["error"], "veto merge stopped on an error that it did not foresee "
                                          "(KeyError: 'lost: the key').")
        self.assertEqual(safe_mode.current(project.repo()), safe)
        self.assertTrue(safe.shut)
        log = Path(safe.log)
        self.assertEqual(log.parent, project.root / ".shared_agent/logs")
        details = log.read_text()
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
        details = Path(first.log).read_text()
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
    def test_it_removes_the_file_and_gives_the_entry_for_the_record(self):
        project = self.project()
        safe = self.enter(project)
        entry = safe_mode.leave(project.repo())
        self.assertEqual(entry, {"since": safe.at, "command": "merge", "error": safe.error,
                                 "log": safe.log, "version": vetolib.VERSION})
        project.state().append("safe-mode", owner="go on", answer=None, **entry)
        self.assertIsNone(safe_mode.current(project.repo()))
        self.assertIsNone(safe_mode.leave(project.repo()))
        self.assertTrue(Path(safe.log).exists())


class Updates(helpers.TestCase):
    def releases(self, *tags):
        """A local repository that stands for the published address."""
        project = self.project(door=False)
        for tag in tags:
            project.git("tag", "-a", "-m", tag, tag)  # annotated, as releases are
        return str(project.root)

    def advice(self, url):
        with mock.patch.object(vetolib, "RELEASES_URL", url):
            return updates.advice()

    def test_a_newer_version_is_recommended(self):
        url = self.releases("v0.1.0", "v0.2.0", "v0.10.1", "v0.9.0")
        said = self.advice(url)
        self.assertIn("veto 0.10.1 is out", said)
        self.assertIn("Updating first is recommended", said)

    def test_pre_releases_and_other_tags_do_not_count(self):
        said = self.advice(self.releases("v0.1.0", "v0.0.9", "v0.2.0-rc1", "v1", "2.0.0", "release/v3.0.0"))
        self.assertEqual(said, "veto %s is the newest version; there is no update." % vetolib.VERSION)

    def test_an_address_that_cannot_be_read(self):
        self.assertIn("could not check for updates", self.advice(str(self.folder / "nothing")))

    def test_no_published_place_yet(self):
        self.assertEqual(vetolib.RELEASES_URL, "")
        self.assertIn("no published place", self.advice(""))

    def fake_git(self, script):
        folder = self.folder / "bin"
        folder.mkdir()
        (folder / "git").write_text("#!/bin/sh\n" + script)
        (folder / "git").chmod(0o755)
        return mock.patch.dict(os.environ, PATH=str(folder) + os.pathsep + os.environ["PATH"])

    def test_no_answer_in_time_is_given_up_with_everything_it_started(self):
        began = time.monotonic()
        # The sleeping child holds the output open, as git's https helper would.
        with self.fake_git("sleep 30\n:\n"), mock.patch.object(updates, "TIMEOUT", 0.5):
            said = self.advice("https://veto.invalid/veto.git")
        self.assertIn("could not check for updates", said)
        self.assertLess(time.monotonic() - began, 10)

    def test_nothing_of_the_caller_reaches_git(self):
        seen = self.folder / "seen"
        with self.fake_git('{ echo "args: $*"; env; } > %s\n' % shlex.quote(str(seen))), \
                mock.patch.dict(os.environ, GIT_ASKPASS="ask", SSH_ASKPASS="ask", GIT_CONFIG_COUNT="0",
                                GIT_SSH_COMMAND="ssh"):
            self.advice("https://veto.invalid/veto.git")
        lines = seen.read_text().splitlines()
        self.assertEqual(lines[0], "args: -c credential.helper= ls-remote --tags --refs "
                                   "https://veto.invalid/veto.git")
        names = {line.split("=")[0] for line in lines[1:]}
        self.assertFalse(names & {"GIT_ASKPASS", "SSH_ASKPASS", "GIT_CONFIG_COUNT", "GIT_SSH_COMMAND"})
        for line in ("HOME=/dev/null", "XDG_CONFIG_HOME=/dev/null", "GIT_DIR=/dev/null",
                     "GIT_TERMINAL_PROMPT=0", "GIT_CONFIG_NOSYSTEM=1"):
            self.assertIn(line, lines)

    def test_no_settings_of_git_can_send_the_question_elsewhere(self):
        url, elsewhere = self.releases("v0.2.0"), self.releases()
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
            self.assertIn("veto 0.2.0 is out", self.advice(url))


if __name__ == "__main__":
    unittest.main()
