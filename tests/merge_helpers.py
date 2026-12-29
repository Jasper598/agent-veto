"""Shared by the tests of `veto merge`: a small shop, its full test run, and a way to time things by."""

import queue
import socket
import subprocess
import sys
import threading

import helpers

WAIT = 60  # seconds after which a test gives up instead of hanging

# The project's own tests: every check_*.py has to run through.
FILES = {
    "test_all.py": "import glob, runpy\nfor f in sorted(glob.glob('check_*.py')): runpy.run_path(f)\n",
    "check_base.py": "",
    "price.py": "def discount(rate):\n    return 100 * (1 - rate)\n",
    ".gitignore": "*.local\n",
}
CHECKS = helpers.command(sys.executable, "-B", "test_all.py")
BROKEN = {"check_broken.py": "assert False, 'broken on purpose'\n"}


def good(name):
    """A change that brings a module and a test of it."""
    return {name + ".py": "VALUE = 1\n", "check_%s.py" % name: "import %s\nassert %s.VALUE == 1\n" % (name, name)}


def answers(output):
    """{branch: what the result line says} from the output of `veto merge`."""
    found = {}
    for line in output.split("\n---")[0].splitlines():
        name, colon, words = line.partition(": ")
        if colon and words.startswith(("in", "sent back", "not judged", "still waiting")):
            found[name] = words
    return found


def backs(project):
    """[(branch, why)] of everything that was ever sent back."""
    return [(e["branch"], e["why"]) for e in project.state().entries() if e["kind"] == "back"]


def waiting(project):
    return [e["branch"] for e in project.state().waiting()]


# What the commands of a test run to hang, to be held still and to leave something running behind. Every
# process of theirs says one word to the server of the test on a connection of its own, which ends with
# that process: so the test can tell when they are all gone. The same on Linux, macOS and Windows.
WAITING = r'''
import os, socket, subprocess, sys, time

what, port = sys.argv[1], int(sys.argv[2])


def say(word):
    line = socket.create_connection(("127.0.0.1", port))
    line.sendall(word.encode() + b"\n")
    line.recv(1)  # until the test has heard it
    return line


def start(*words):
    subprocess.Popen([sys.executable, "-B", __file__, words[0], str(port), *words[1:]])


def wait_for(path):
    while not os.path.exists(path):
        time.sleep(0.01)


if what == "child":  # says that it runs, notes that in the file it is given, and goes on
    line = say("child")
    open(sys.argv[3], "w").close()
    time.sleep(600)
elif what == "gate":  # the first run takes the file and waits; those after it go on
    try:
        os.remove(sys.argv[3])
    except FileNotFoundError:
        sys.exit()
    say("started").recv(1)  # until the test says so, or is gone
elif what == "beat":  # something that setup leaves running: it writes to the file every few moments
    while True:
        with open(sys.argv[3], "a") as file:
            file.write(".")
        time.sleep(0.02)
elif what == "serve":
    start("beat", sys.argv[3])
    wait_for(sys.argv[3])
elif what == "served":  # succeeds while what "serve" left is still running
    size = os.path.getsize(sys.argv[3])
    deadline = time.monotonic() + 20
    while os.path.getsize(sys.argv[3]) == size:
        if time.monotonic() > deadline:
            sys.exit("what setup started is not running any more")
        time.sleep(0.02)
else:  # "hang" or "leave": starts a child of its own, says so, and never ends or ends at once
    words = sys.argv[3:]
    if words[:1] == ["--when"] and not os.path.exists(words[1]):
        sys.exit()
    line = say("started")
    up = "%s.%d" % (__file__, os.getpid())
    start("child", up)
    wait_for(up)
    if words[:1] == ["--mark"]:
        open(words[1], "w").close()  # for whoever waits until it runs
    if what == "hang":
        time.sleep(600)
'''


class Pipe:
    """The server that what a command starts speaks to (WAITING)."""

    def __init__(self, case):
        self.script = case.folder / "waiting.py"
        self.script.write_text(WAITING, encoding="utf-8")
        self.server = socket.create_server(("127.0.0.1", 0))
        self.server.settimeout(0.05)  # how often the listener looks whether the test is over
        self.port = self.server.getsockname()[1]
        self.connections, self.words, self.over = [], queue.Queue(), threading.Event()
        # Whatever connects is heard at once, whatever the test is doing: Windows throws away what was not
        # read yet when the process that sent it is stopped outright.
        self.listener = threading.Thread(target=self._listen, daemon=True)
        self.listener.start()
        case.addCleanup(self.close)

    def _listen(self):
        while not self.over.is_set():
            try:
                connection, _ = self.server.accept()
            except TimeoutError:
                continue
            connection.settimeout(WAIT)
            self.connections.append(connection)
            word = b""
            try:
                while not word.endswith(b"\n"):
                    part = connection.recv(100)
                    if not part:
                        break
                    word += part
                connection.sendall(b".")  # heard: it may go on
            except OSError:  # it was stopped while it spoke
                pass
            self.words.put(word.strip().decode())

    def command(self, what, *words):
        return helpers.command(sys.executable, "-B", self.script, what, self.port, *words)

    def hang(self, *words):
        """A command that starts a child of its own, says so, and never ends. With "--when", <name>, only
        where there is a file <name>; with "--mark", <path>, it makes that file once the child runs."""
        return self.command("hang", *words)

    def leave(self):
        """A command that starts a child of its own, says so, and ends."""
        return self.command("leave")

    def hear(self):
        """The word of the next process that connects."""
        try:
            return self.words.get(timeout=WAIT)
        except queue.Empty:
            raise AssertionError("nothing was said to the server of the test") from None

    def started(self):
        """Returns once the command runs, and its child too."""
        said = sorted([self.hear(), self.hear()])
        if said != ["child", "started"]:
            raise AssertionError("the command did not start: %s" % said)

    def gone(self):
        """Returns once every process that connected has ended."""
        for connection in self.connections:
            try:
                while connection.recv(4096):
                    pass
            except ConnectionError:  # what Windows gives for a process that was stopped outright
                pass
            except TimeoutError:
                raise AssertionError("a process that the command started still runs") from None

    def close(self):
        self.over.set()
        self.listener.join()
        for connection in self.connections:
            connection.close()
        self.server.close()


class Gate:
    """Holds the first test run still until open() is called."""

    def __init__(self, case):
        self.pipe = Pipe(case)
        hold = case.folder / "hold"
        hold.touch()
        self.command = self.pipe.command("gate", hold)

    def reached(self):
        said = self.pipe.hear()
        if said != "started":
            raise AssertionError("the command did not reach the gate: %r" % said)

    def open(self):
        self.pipe.connections[0].sendall(b"\n")


class ShopCase(helpers.TestCase):
    def shop(self, files=None, setup=(), test=(CHECKS,), version="v1", **settings):
        """A project with tests and the version `version` open (None: none is). Every full run first
        notes the commit it is testing."""
        project = self.project({**FILES, **(files or {})})
        self.tested = self.folder / "tested commits"
        note = "git rev-parse HEAD >> " + helpers.command(self.tested)
        project.configure(setup=[note, *setup], test=list(test), **settings)
        if version:
            project.start_version(version)
        return project

    def runs(self):
        """How many full test runs there were."""
        return len(self.tested.read_text(encoding="utf-8").split()) if self.tested.exists() else 0

    def merge(self, project, *names, code=0):
        done = project.veto("merge", *names)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done

    def start(self, project, *args):
        """`veto merge` in the background."""
        process = subprocess.Popen(
            [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "merge", *args], cwd=project.root,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, **helpers.to_be_stopped())
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def queued(self, process):
        """Returns once `process` has handed in and waits for the one that holds the lock."""
        line = process.stderr.readline()
        self.assertIn("waiting for another veto", line)

    def end(self, process, code=0):
        out, err = process.communicate(timeout=WAIT)
        self.assertEqual(process.returncode, code, out + err)
        return out, err

    def assert_clean(self, project):
        """No temporary checkout is left, on record or on disk."""
        self.assertEqual([w.path for w in project.repo().worktrees() if w.path.name.startswith("veto-")], [])
        self.assertEqual(project.state().checkout_paths(), [])
        self.assertEqual(list(helpers.TMP.glob("veto-*")), [])
