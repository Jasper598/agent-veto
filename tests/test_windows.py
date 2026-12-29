"""Native Windows support (handbook 7, item 23). Every test runs on Linux and macOS too, where it checks that
the shared code behaves as before."""

import atexit
import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers
from stand_ins import only_these_clis, only_tools
from vetolib import agents, door, install, look, osutil, panel, proc, status, updates
from vetolib.repo import Attention
from vetolib.state import replace_file

WINDOWS = osutil.WINDOWS
VETO = str(helpers.SKILL / "scripts" / "veto.py")
WAIT = 60  # seconds after which a test gives up instead of hanging
KEY = "DEEPSEEK_API_KEY"  # the settings below name it in small letters
# Git's objects are read-only, which stops a plain rmtree on Windows.
atexit.register(osutil.rmtree, helpers.WORLD, True)
# Windows drops a variable that is set to nothing, and veto would look online for updates; a blank one stays.
if not os.environ.get("AGENT_VETO_RELEASES_URL"):
    os.environ["AGENT_VETO_RELEASES_URL"] = " "

# Writes the arguments it got into the file that VETO_ARGUMENTS names.
ARGUMENTS = r'''
import json, os, sys
with open(os.environ["VETO_ARGUMENTS"], "w", encoding="utf-8") as file:
    json.dump(sys.argv[1:], file)
'''
# An adviser that answers which key variables it can see: into -o for codex, else into VETO_OUTPUT_FILE.
ADVISER = r'''
import os, sys
sys.stdin.read()
seen = sorted(name for name in os.environ if name.upper() == "DEEPSEEK_API_KEY")
out = sys.argv[sys.argv.index("-o") + 1] if "-o" in sys.argv else os.environ["VETO_OUTPUT_FILE"]
with open(out, "w", encoding="utf-8") as file:
    file.write("keys seen: %d\n" % len(seen))
'''
# `opencode models`, which names a model after what it can see.
OPENCODE = r'''
import os
leaked = any(name.upper() == "DEEPSEEK_API_KEY" for name in os.environ)
print("test/leaked" if leaked else "test/clean")
'''
# A test command that writes its number into the file it is given, and does not end.
SLEEPS = r'''
import os, sys, time
with open(sys.argv[1], "w") as file:
    file.write("%d\n" % os.getpid())
time.sleep(120)
'''
# A program that starts another one, which keeps its output open, and ends.
STARTS_AND_ENDS = r'''
import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; print('up', flush=True); time.sleep(120)"],
                 stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr)
'''
# A git that never answers, with a helper of its own, whose number it writes into the file "sleeper".
HANGS = r'''
import subprocess, sys, time
from pathlib import Path
helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdout=sys.stdout)
Path(__file__).with_name("sleeper").write_text(str(helper.pid))
time.sleep(120)
'''


def alive(pid):
    """True while the process `pid` runs."""
    if WINDOWS:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(wintypes.HANDLE(handle), ctypes.byref(code))
        kernel32.CloseHandle(wintypes.HANDLE(handle))
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # one that has ended and that nobody has taken note of yet does not run
        return Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


class Case(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(osutil.rmtree, self.folder, True)

    def tool(self, folder, name, code):
        """A program `name` in `folder` that runs the Python `code`. Returns the file that PATH finds."""
        folder.mkdir(parents=True, exist_ok=True)
        script = folder / (name + ".py")
        script.write_text(code, encoding="utf-8")
        if WINDOWS:
            wrapper = folder / (name + ".cmd")
            wrapper.write_text('@"%s" "%%~dp0%s.py" %%*\n' % (sys.executable, name), encoding="oem")
        else:
            wrapper = folder / name
            wrapper.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, script))
            wrapper.chmod(0o755)
        return wrapper

    @contextlib.contextmanager
    def environment(self, path=None, **values):
        """os.environ without Orca's session and with `values`; `path` comes first on PATH."""
        with mock.patch.dict(os.environ, values):
            for name in ("ORCA_AGENT_SESSION_ID", "ORCA_TERMINAL_HANDLE"):
                os.environ.pop(name, None)
            os.environ["ORCA_CLI_COMMAND"] = str(self.folder / "no orca")  # not the real one, if there is one
            if path is not None:
                os.environ["PATH"] = str(path) + os.pathsep + os.environ["PATH"]
            yield

    def done(self, run, code=0):
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return run.stdout + run.stderr


class Locks(Case):
    def test_only_a_held_lock_shows_as_busy_and_two_who_ask_do_not_see_each_other(self):
        project = self.project()
        repo, state = project.repo(), project.state()
        self.assertFalse(status.snapshot(repo)["busy"])
        self.assertFalse((state.dir / "lock").exists())  # asking creates nothing
        with state.lock():
            self.assertTrue(status.snapshot(repo)["busy"])
        self.assertFalse(status.snapshot(repo)["busy"])
        with open(state.dir / "lock", "rb") as other:  # as another page that asks right now holds it
            self.assertTrue(osutil.lock(other, shared=True, wait=False))
            self.assertFalse(status.snapshot(repo)["busy"])
            with state.lock(wait=False) as held:
                self.assertFalse(held)
            osutil.unlock(other)
        seen = []
        askers = [threading.Thread(target=lambda: seen.append(status.snapshot(repo)["busy"])) for _ in range(4)]
        for asker in askers:
            asker.start()
        for asker in askers:
            asker.join(WAIT)
        self.assertEqual(seen, [False] * 4)

    def test_a_command_waits_for_the_lock_and_gets_it_once_it_is_free(self):
        project = self.project()
        code = ("import sys\n"
                "from vetolib.repo import Repo\n"
                "from vetolib.state import State\n"
                "with State(Repo(sys.argv[1])).lock() as held:\n"
                "    print(held, flush=True)\n")
        with project.state().lock():
            waiter = helpers.python(code, project.root)
            self.assertIn("waiting for another veto command", waiter.stderr.readline())
            time.sleep(0.3)
            self.assertIsNone(waiter.poll())
        self.assertEqual(helpers.finish(waiter)[:2], (0, "True\n"))

    def test_uninstalling_leaves_no_lock_and_nothing_else_behind(self):
        project = self.project()
        project.configure()
        self.done(project.veto("init", "--yes"))
        self.assertTrue((project.root / ".git/agent-veto/lock").exists())
        self.done(project.veto("uninstall", "--yes"))
        self.assertFalse((project.root / ".git/agent-veto").exists())


class Files(Case):
    def test_a_file_that_is_open_for_a_moment_is_still_replaced_and_removed(self):
        path = self.folder / "state.json"
        replace_file(path, b"old\n")
        for step, expected in ((lambda: replace_file(path, b"new\n"), b"new\n"),
                               (lambda: osutil.unlink(path), None)):
            reader = open(path, "rb")  # as veto panel or a virus scanner reads it
            closing = threading.Timer(0.06, reader.close)
            closing.start()
            step()
            closing.join(WAIT)
            self.assertEqual(path.read_bytes() if path.exists() else None, expected)

    def test_read_only_files_are_removed_too(self):
        project = self.project()
        project.git("gc", "--quiet")
        packed = list((project.root / ".git/objects/pack").glob("*.pack"))
        self.assertTrue(packed)
        self.assertFalse(packed[0].stat().st_mode & 0o222)  # as Git writes them
        osutil.rmtree(project.root)
        self.assertFalse(project.root.exists())

    def test_what_can_be_removed_goes_even_when_one_file_stays(self):
        folder = self.folder / "tree"
        for name in ("a", "m", "z"):
            (folder / name).mkdir(parents=True)
            (folder / name / "file").write_bytes(b"x")
        with open(folder / "a" / "file", "rb"):  # on Windows it cannot be removed while this lasts
            osutil.rmtree(folder, ignore_errors=True)
            self.assertFalse((folder / "m").exists())
            self.assertFalse((folder / "z").exists())


class Programs(Case):
    def test_a_program_in_the_current_folder_is_not_taken_for_the_one_on_path(self):
        here, there = self.folder / "project", self.folder / "tools"
        self.tool(here, "veto-tool", "raise SystemExit(3)")
        real = self.tool(there, "veto-tool", "print('real')")
        with contextlib.chdir(here):
            env = {**os.environ, "PATH": str(there)}
            self.assertTrue(osutil.same_path(proc.which("veto-tool", env), real))
            done = proc.captured(["veto-tool"], cwd=here, timeout=WAIT, env=env)
            self.assertEqual((done.returncode, done.stdout.split()), (0, [b"real"]))
            self.assertIsNone(proc.which("veto-tool", {**os.environ, "PATH": ""}))
            if WINDOWS:  # where the current folder is searched by default, and "." on PATH is one more way
                for path in (".", os.pathsep.join(["", "."]), "tools"):
                    self.assertIsNone(proc.which("veto-tool", {**os.environ, "PATH": path}), path)
                with self.assertRaises(FileNotFoundError):
                    proc.command_line(["veto-tool"], {**os.environ, "PATH": "."})

    def test_arguments_reach_a_program_just_as_they_are(self):
        given = ["", "plain", "two words", "a&echo injected>injected.txt", "a|b<c>d^e", "%PATH%", "%%", "100% sure",
                 "50%!x!", "中文 参数 项目", 'say "hi"', "back\\slash\\", "a\\\"b", "(x) [y] {z};=,", "tab\there",
                 "--option=value with spaces", "&&||", "'single'", "`tick`", "$HOME"]
        self.tool(self.folder / "tools 工具", "recorder", ARGUMENTS)
        out = self.folder / "arguments.json"
        with contextlib.chdir(self.folder), self.environment(path=self.folder / "tools 工具", VETO_ARGUMENTS=str(out)):
            done = proc.captured(["recorder", *given], cwd=self.folder, timeout=WAIT, env=dict(os.environ))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), given)
        self.assertEqual(list(self.folder.rglob("injected.txt")), [])

    @unittest.skipUnless(WINDOWS, "batch files are Windows's")
    def test_arguments_pass_the_shim_that_npm_writes(self):
        folder = self.folder / "npm 目录"
        self.tool(folder, "recorder", ARGUMENTS)
        shim = folder / "shim.cmd"  # what npm writes for a command of a package
        shim.write_text('@ECHO off\nGOTO start\n:find_dp0\nSET dp0=%~dp0\nEXIT /b\n:start\nSETLOCAL\n'
                        'CALL :find_dp0\nSET "_prog=' + sys.executable + '"\n'
                        'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\recorder.py" %*\n',
                        encoding="oem")
        given = ["a b", "&calc", "%OS%", "100%", "中文", 'x"y', "^^"]
        out = self.folder / "arguments.json"
        with self.environment(VETO_ARGUMENTS=str(out)):
            done = proc.captured([str(shim), *given], cwd=self.folder, timeout=WAIT, env=dict(os.environ))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), given)
        with self.assertRaisesRegex(OSError, "line break"):
            proc.command_line([str(shim), "one\ntwo"])

    def test_stopping_a_program_stops_what_it_started_also_after_it_ended(self):
        process = proc.popen(proc.command_line([sys.executable, "-c", STARTS_AND_ENDS]), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(proc.kill_group, process)
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.stdout.close)
        self.assertEqual(process.stdout.readline().strip(), b"up")
        process.wait(WAIT)  # the first one is gone; what it started keeps the pipe open
        proc.kill_group(process)
        rest = []
        reader = threading.Thread(target=lambda: rest.append(process.stdout.read()), daemon=True)
        reader.start()
        reader.join(30)
        self.assertFalse(reader.is_alive(), "what the program started still runs")

    def test_a_question_about_updates_that_hangs_is_given_up_and_nothing_stays(self):
        fakes = self.folder / "hangs"
        self.tool(fakes, "git", HANGS)
        with self.environment(path=fakes), mock.patch.object(updates, "TIMEOUT", 5):
            started = time.monotonic()
            self.assertIsNone(updates._releases("https://example.invalid/veto.git"))
        self.assertLess(time.monotonic() - started, 30)
        sleeper = int((fakes / "sleeper").read_text())
        deadline = time.monotonic() + 30
        while alive(sleeper) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(alive(sleeper))


class Keys(Case):
    """An api_key_env named in small letters keeps the variable out, however the variable is written."""

    def project_with_a_key(self, first_adviser, **settings):
        project = self.project({"check.py": "import os, sys\nsys.exit(any(name.upper() == %r for name in "
                                            "os.environ))\n" % KEY})
        api = {"api_base": "https://api.example.com/v1", "model": "m", "api_key_env": KEY.lower()}
        project.configure(advisers=[first_adviser, api], test=['"%s" check.py' % sys.executable], **settings)
        project.write(".shared_agent/plans/v1.md", "Add login.\n")
        return project

    def answer(self, project):
        return (project.root / ".shared_agent/looks/v1/plan-1.md").read_text(encoding="utf-8")

    def test_the_tests_of_merge_and_release_do_not_see_it(self):
        project = self.project_with_a_key({"agent": "claude", "model": "m"})
        project.start_version()
        with self.environment(**{KEY: "placeholder"}):
            self.assertIn("Tests: passed", self.done(project.veto("release", "v1", "--no-look")))
            project.work("login", {"login.py": "L = 1\n"})
            self.done(project.veto("merge", "login"))

    def test_an_adviser_command_does_not_see_it(self):
        adviser = self.tool(self.folder / "advisers", "adviser", ADVISER)
        command = '"%s" "%s"' % (sys.executable, adviser.with_suffix(".py"))
        project = self.project_with_a_key({"command": command, "model": "m"})
        with self.environment(**{KEY: "placeholder"}):
            self.done(project.veto("look", "plan", "v1"))
        self.assertEqual(self.answer(project), "keys seen: 0\n")

    def test_an_adviser_cli_does_not_see_it(self):
        self.tool(self.folder / "clis", "codex", ADVISER)
        project = self.project_with_a_key({"agent": "codex", "model": "m"})
        with self.environment(path=self.folder / "clis", **{KEY: "placeholder"}):
            self.done(project.veto("look", "plan", "v1"))
        self.assertEqual(self.answer(project), "keys seen: 0\n")

    def test_the_tools_that_say_what_they_have_do_not_see_it(self):
        self.tool(self.folder / "clis", "opencode", OPENCODE)
        project = self.project_with_a_key({"agent": "claude", "model": "m"})
        # Nothing else on PATH: the catalog asks every tool that it finds there, one installed here too.
        with self.environment(PATH=only_tools(self.folder / "clis"), **{KEY: "placeholder"}):
            catalog = agents.discover_catalog(project.repo())
        [opencode] = [entry for entry in catalog["installed"] if entry["agent"] == "opencode"]
        self.assertEqual([model["id"] for model in opencode["models"]], ["test/clean"])


class Output(Case):
    """What veto says through a pipe, and what stops it (handbook 7, item 23)."""

    def test_a_pipe_gets_utf_8(self):
        project = self.project()
        project.configure()
        project.start_version()
        done = subprocess.run([sys.executable, VETO, "merge", "登录"], cwd=project.root, capture_output=True,
                              stdin=subprocess.DEVNULL)
        self.assertIn("登录: sent back: no such branch", done.stdout.decode("utf-8"))
        done = subprocess.run([sys.executable, VETO, "-C", "没有的文件夹", "status"], cwd=self.folder,
                              capture_output=True, stdin=subprocess.DEVNULL)
        self.assertIn("没有的文件夹", done.stderr.decode("utf-8"))

    def test_a_reader_that_has_gone_gets_one_line_and_no_traceback(self):
        project = self.project({"check.py": ""})
        project.configure(test=['"%s" check.py' % sys.executable])
        project.start_version()
        project.work("login", {"login.py": "L = 1\n"})
        read, write = os.pipe()
        os.close(read)  # as after `| head`
        try:
            done = subprocess.run([sys.executable, VETO, "merge", "login"], cwd=project.root, stdout=write,
                                  stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        finally:
            os.close(write)
        said = done.stderr.decode("utf-8")
        self.assertEqual(done.returncode, 2, said)
        self.assertIn("the output was cut off", said)
        self.assertNotIn("Traceback", said)
        self.assertNotIn("Exception ignored", said)

    @unittest.skipUnless(WINDOWS, "Ctrl-Break is Windows's")
    def test_ctrl_break_stops_a_merge_as_ctrl_c_does(self):
        testing = self.folder / "testing"
        project = self.project({"check.py": SLEEPS})
        project.configure(test=['"%s" check.py "%s"' % (sys.executable, testing)])
        project.start_version()
        project.work("login", {"login.py": "L = 1\n"})
        worktrees = project.git("worktree", "list")

        def merge():
            process = subprocess.Popen([sys.executable, VETO, "merge", "login"], cwd=project.root, encoding="utf-8",
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)  # to be stopped alone
            self.addCleanup(process.kill)
            return process

        def stop(process):
            process.send_signal(signal.CTRL_BREAK_EVENT)
            said = process.communicate(timeout=WAIT)[1]
            self.assertEqual(process.returncode, 2, said)
            self.assertIn("stopped before it was done", said)

        with project.state().lock():  # first while it waits for another command, where only veto.py listens
            waiting = merge()
            self.assertIn("waiting for another veto command", waiting.stderr.readline())
            stop(waiting)
        running = merge()  # then while the tests run, which are stopped and cleared away
        deadline = time.monotonic() + WAIT
        while not (testing.exists() and testing.read_text().endswith("\n")) and time.monotonic() < deadline:
            time.sleep(0.05)
        stop(running)
        self.assertFalse(alive(int(testing.read_text())))
        self.assertEqual((project.git("worktree", "list"), project.state().checkout_paths()), (worktrees, []))


class Veto(Case):
    def test_the_door_and_the_commands_work_from_start_to_end(self):
        project = self.project({"check.py": "import sys\nsys.exit(0)\n"}, door=False)
        project.configure(test=['"%s" check.py' % sys.executable])
        self.done(project.veto("init", "--yes"))
        hook = (project.root / ".git/hooks/reference-transaction").read_bytes()
        self.assertEqual(hook, door.HOOK)
        self.assertNotIn(b"\r", hook)
        project.start_version()
        commit = project.work("login", {"login.py": "L = 1\n", "中文 文件.txt": "内容\n"})
        self.assertIn("login: in", self.done(project.veto("merge", "login")))
        self.assertEqual(project.rev("main^2"), commit)
        merged = project.rev()
        project.commit({"x.txt": "x\n"}, cwd=project.worktree("other"))
        refused = project.git("update-ref", "refs/heads/main", "other", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("agent-veto:", refused.stderr)
        self.assertEqual(project.rev(), merged)
        self.assertIn("door: locked", self.done(project.veto("status")))
        self.done(project.veto("uninstall", "--yes"))
        self.assertFalse((project.root / ".git/agent-veto").exists())

    def test_the_door_holds_and_lets_in_where_git_turns_line_ends_into_crlf(self):
        only_these_clis(self, "claude")
        project = self.project({"price.py": "PRICE = 1\n"}, door=False)
        project.git("config", "core.autocrlf", "true")  # Git for Windows offers that as it is installed
        (project.root / "price.py").unlink()
        project.git("checkout", "--quiet", "--", "price.py")  # checked out as such a repository has it
        self.assertEqual((project.root / "price.py").read_bytes(), b"PRICE = 1\r\n")
        # The temporary checkout that the tests run in has it so too.
        project.configure(test=[helpers.python_command(
            "import sys; sys.exit(open('price.py', 'rb').read() != b'PRICE = 1\\r\\n')")])
        self.done(project.veto("init", "--yes"))
        project.start_version()
        before = project.rev()
        project.write("price.py", "PRICE = 2\r\n")
        refused = project.git("commit", "--quiet", "--all", "-m", "by hand", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("agent-veto:", refused.stderr)
        project.git("checkout", "--quiet", "HEAD", "--", "price.py")
        project.work("login", {"login.py": "L = 1\n"})
        refused = project.git("update-ref", "refs/heads/main", "login", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("agent-veto:", refused.stderr)
        self.assertEqual(project.rev(), before)
        self.assertIn("login: in", self.done(project.veto("merge", "login")))
        self.assertEqual((project.root / "login.py").read_bytes(), b"L = 1\r\n")
        self.assertEqual(project.git("status", "--porcelain"), "")

    def test_the_owners_exclude_lines_stay_byte_for_byte(self):
        project = self.project(door=False)
        project.configure()
        exclude = project.root / ".git/info/exclude"
        mine = b"# mine\r\n*.tmp\r\nnotes/\n"
        exclude.write_bytes(mine)
        self.done(project.veto("init", "--yes"))
        self.assertEqual(exclude.read_bytes(), mine + b".shared_agent/\n.worktrees/\n")
        self.done(project.veto("uninstall", "--yes"))
        self.assertEqual(exclude.read_bytes(), mine)

    def test_a_feature_name_that_cannot_be_a_file_name_is_refused_before_anything_is_written(self):
        for name in ("a?", "a*", "a:b", "a<b", "a>b", 'a"b', "a|b", "a\\b", "a/b", "a\x01b", "ends."):
            with self.subTest(name=name), self.assertRaises(Attention):
                look._features([name + "=login"])
        project = self.project()
        project.configure()
        project.write(".shared_agent/plans/v1.md", "Add login.\n")
        project.start_version()
        project.work("login", {"login.py": "L = 1\n"})
        self.done(project.veto("merge", "login"))
        with self.environment():
            for name in ("why?", "all*", "a:b"):
                self.assertIn("cannot hold", self.done(project.veto("look", "code", "v1", "--feature",
                                                                    name + "=login"), code=2))
        self.assertFalse((project.root / ".shared_agent/looks").exists())
        self.assertNotIn("look", [entry["kind"] for entry in project.state().entries()])

    def test_a_test_command_of_several_lines_is_never_cut_short(self):
        project = self.project()
        project.configure(test=["true\ntest ! -e login.py"])  # main passes, the branch fails on the second line
        project.start_version()
        project.work("login", {"login.py": "L = 1\n"})
        if WINDOWS:  # cmd.exe would run the first line only
            self.assertIn("runs only the first line", self.done(project.veto("merge", "login"), code=2))
        else:
            self.assertIn("tests failed", self.done(project.veto("merge", "login"), code=1))

    def test_output_that_nobody_reads_is_no_fault(self):
        code = ("import os, sys\n"
                "from vetolib import safe_mode\n"
                "try:\n"
                "    for _ in range(100000):\n"
                "        print('x' * 100)\n"
                "    sys.stdout.flush()\n"
                "except OSError as error:\n"
                "    sys.stderr.write('unforeseen' if safe_mode.unforeseen(error) else 'foreseen')\n"
                "sys.stderr.flush()\n"
                "os._exit(0)\n")
        process = helpers.python(code)
        process.stdout.readline()
        process.stdout.close()
        with process.stderr:
            self.assertEqual(process.stderr.read(), "foreseen")
        process.wait(WAIT)
        process.stdin.close()

    def test_the_page_shows_only_the_logs_of_the_log_folder(self):
        project = self.project()
        repo, logs = project.repo(), project.root / ".shared_agent" / "logs"
        project.write(".shared_agent/logs/a.log", "inside\n")
        outside = project.write("elsewhere/b.log", "outside\n")
        self.assertEqual(status._log_tail(repo, str(logs / "a.log")), ["inside"])
        self.assertEqual(status._log_tail(repo, str(outside)), [])
        link = logs / "link"
        if WINDOWS:  # a junction, which needs no special right
            import _winapi
            _winapi.CreateJunction(str(outside.parent), str(link))
        else:
            link.symlink_to(outside.parent)
        self.assertEqual(status._log_tail(repo, str(link / "b.log")), [])

    def test_the_command_that_runs_pytest_runs_a_real_python(self):
        (self.folder / "pytest.ini").write_text("")
        setup, [command] = install._detect_tests(self.folder)
        self.assertTrue(command.endswith(" -m pytest -q"), command)
        if not WINDOWS:
            self.assertEqual(command, "python3 -m pytest -q")
        runs = command.removesuffix(" -m pytest -q") + ' -c "import sys"'
        self.assertEqual(subprocess.run(runs, shell=True, cwd=self.folder, capture_output=True).returncode, 0, runs)

    def test_the_panel_names_the_prompt_file_as_the_shell_there_does(self):
        self.assertEqual(b'"%VETO_PROMPT_FILE%"' in panel.PAGE, WINDOWS)
        self.assertEqual(b'"$VETO_PROMPT_FILE"' in panel.PAGE, not WINDOWS)

    def test_a_port_that_is_in_use_is_not_taken_a_second_time(self):
        project = self.project()
        with panel.Panel(project.repo()) as first:
            with self.assertRaises(OSError):
                panel.Panel(project.repo(), first.port).server_close()


if __name__ == "__main__":
    unittest.main()
