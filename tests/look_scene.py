"""Shared by the tests of `veto look`: a project with a plan, and stand-ins for orca, codex and claude.

PATH holds only git, what the hook needs and the stand-ins, so no test reaches a real model or a real
Orca. The stand-ins note what they got, and the model name says what a codex or claude does:

    answers  gives its advice            fails   leaves half an answer and ends with 1
    silent   gives nothing               errors  claude says is_error
    garbled  claude prints no JSON       picky   fails when it is shown search.py, else answers
    meets    answers only once a second one is running too
    hangs    says so to the server whose port is in the file "pipe", starts a child, and never ends
"""

import json
import os
from datetime import datetime, timedelta
from unittest import mock

import helpers
from stand_ins import only_tools, program, program_file, snapshot
from vetolib import osutil

PLAN = "Add search and login.\n"
FILES = {"app.py": "VALUE = 1\n", "tests/test_app.py": "old\n", "tests/test_gone.py": "old\n",
         "tests/data.lock": "1\n", "docs/spec.md": "old\n", "readme.txt": "base\n"}
NOT_OF_THIS_SESSION = ("ORCA_", "CLAUDE", "ANTHROPIC_")  # of the session that runs the tests

CLI = r'''
import json, os, socket, subprocess, sys, time
from pathlib import Path

here = Path(__file__).resolve().parent
name, args = Path(__file__).stem, sys.argv[1:]
model = args[args.index("-m" if name == "codex" else "--model") + 1]
draft = Path(args[args.index("-o") + 1]) if name == "codex" else None
sys.stdin.reconfigure(encoding="utf-8")  # as veto writes it, on Windows too
prompt = sys.stdin.read()
with open(here / "calls.jsonl", "a", encoding="utf-8") as log:
    # Of the environment only the names are noted, and the HOME it got: the values of others may be secrets.
    log.write(json.dumps({"cli": name, "model": model, "argv": args, "stdin": prompt, "cwd": os.getcwd(),
                          "env": sorted(os.environ), "home": os.environ.get("HOME"),
                          "head": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                                 text=True).stdout.strip(),
                          "files": sorted(os.listdir("."))}) + "\n")


def say(text, **more):
    if name == "codex":
        draft.write_text(text, encoding="utf-8")
    else:
        print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text, **more}))


if model == "picky":
    model = "fails" if "search.py" in prompt else "answers"
if model == "meets":
    (here / ("met-%d" % os.getpid())).touch()
    deadline = time.monotonic() + 60
    while len(list(here.glob("met-*"))) < 2:
        if time.monotonic() > deadline:
            sys.exit("nobody else came")
        time.sleep(0.02)
    model = "answers"
if model == "hangs":
    port = int((here / "pipe").read_text(encoding="utf-8"))
    line = socket.create_connection(("127.0.0.1", port))
    child = ("import socket, time; line = socket.create_connection(('127.0.0.1', %d)); "
             "line.sendall(b'child\\n'); line.recv(1); time.sleep(600)") % port
    subprocess.Popen([sys.executable, "-c", child])
    line.sendall(b"started\n")
    line.recv(1)  # until the test has heard it
    time.sleep(600)
elif model == "answers":
    say("Advice from %s %s\n" % (name, model))
elif model == "fails":
    if draft:
        draft.write_text("half an ans", encoding="utf-8")
    sys.exit("no credit left")
elif model == "errors":
    say("Not logged in", is_error=True)
elif model == "silent":
    if name == "claude":
        say("  \n")
elif model == "garbled":
    print("Warning: something is not as it was")
'''

ORCA = r'''
import json, os, sys
from pathlib import Path

here = Path(__file__).resolve().parent
args = sys.argv[1:]
sys.stdout.reconfigure(encoding="utf-8")  # as Orca does, on Windows too
orca = json.loads((here / "orca.json").read_text(encoding="utf-8"))
if args[:2] == ["repo", "list"]:
    if "--json" not in args:
        for repo in orca["repos"]:
            print("%s  %s  %s" % (repo["id"], repo["displayName"], repo["path"]))
    elif orca["no_json"]:
        sys.exit("unknown option: --json")
    else:
        print(json.dumps({"id": "r1", "ok": True, "result": {"repos": orca["repos"]}}))
    sys.exit(0)
if args[:2] != ["orchestration", "worker-start"]:
    sys.exit("unexpected: %s" % args)
record = Path(orca["repos"][0]["path"]) / ".git/agent-veto/log.jsonl"
with open(here / "orca-calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": args, "cwd": os.getcwd(),
                          "spec": Path(args[args.index("--spec-file") + 1]).read_text(encoding="utf-8"),
                          "looks_on_record": record.read_text(encoding="utf-8").count('"kind": "look"')}) + "\n")
number = len((here / "orca-calls.jsonl").read_text(encoding="utf-8").splitlines())
how = orca["starts"][number - 1] if number <= len(orca["starts"]) else "ok"
if how == "refused":
    print(json.dumps({"id": "local", "ok": False,
                      "error": {"code": "runtime_unavailable", "message": "Orca is not running"}}))
    sys.exit(1)
workspace = here / ("workspace %d" % number)
workspace.mkdir()
ident = "%s::%s" % (orca["repos"][0]["id"], workspace)
receipt = {"dispatchId": "ctx_%d" % number, "taskId": "task_%d" % number, "state": "ready", "workspace": ident}
if how == "fail":  # after the workspace was made
    receipt.update(state="failed", failedStage="agent_start", lastError="the agent did not come up",
                   residualResources=["worktree " + ident, "terminal term_%d" % number])
    print(json.dumps({"ok": False, "result": receipt}))
    sys.exit("error: start_failed: agent_start: the agent did not come up")
print(json.dumps({"ok": True, "result": receipt}))
'''


class LookCase(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.fakes = self.folder / "fakes"
        self.fakes.mkdir()
        path = only_tools(self.fakes)
        self.stand_in("codex", "claude", "orca")
        environment = {name: value for name, value in os.environ.items() if not name.startswith(NOT_OF_THIS_SESSION)}
        environment.update(PATH=path, ORCA_CLI_COMMAND=str(program_file(self.fakes, "orca")))
        patch = mock.patch.dict(os.environ, environment, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def stand_in(self, *names):
        for name in names:
            program(self.fakes, name, ORCA if name == "orca" else CLI)

    def in_orca(self, project, *starts, repos=None, no_json=False):
        """This session is Orca's, which knows `repos` (the project by default); `starts` says in turn
        how each worker-start ends: "ok", "fail" or "refused"."""
        if repos is None:
            repos = [{"id": "repo-1", "path": str(project.root), "displayName": "my project"}]
        content = {"repos": repos, "starts": starts, "no_json": no_json}
        (self.fakes / "orca.json").write_text(json.dumps(content), encoding="utf-8")
        os.environ["ORCA_AGENT_SESSION_ID"] = "session-1"

    # --- the project

    def scene(self, advisers=("codex answers",), test=("exit 0",), **settings):
        """A project with the plan of v1. Advisers are "<agent> <model>"; tests are a shell command."""
        project = self.project(FILES)
        named = [{"agent": a.split()[0], "model": a.split()[1], "effort": "high"} for a in advisers]
        project.configure(advisers=named, test=list(test), **settings)
        project.write(".shared_agent/plans/v1.md", PLAN)
        return project

    def veto(self, project, *args):
        done = project.veto(*args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def merge(self, project, branch, files, message=None):
        project.work(branch, files, message)
        self.veto(project, "merge", branch)

    def two_features(self, **settings):
        """The version v1 open, with the branches search and login in and a change of the owner's own."""
        project = self.scene(**settings)
        project.start_version()
        self.merge(project, "search", {"search.py": "S\n"})
        self.merge(project, "login", {"login.py": "L\n", "login.lock": "x\n"})
        project.write("app.py", "VALUE = 2\n")
        self.veto(project, "allow", "--said", "my own change")
        return project

    # --- what happened

    def look(self, project, *args, code=0):
        done = project.veto("look", *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def looks_folder(self, project):
        return project.root / ".shared_agent" / "looks" / "v1"

    def task(self, project, name):
        return (self.looks_folder(project) / (name + ".task.md")).read_text(encoding="utf-8")

    def record(self, project, kind="look"):
        return [entry for entry in project.state().entries() if entry["kind"] == kind]

    def calls(self, name="calls"):
        path = self.fakes / (name + ".jsonl")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def orca_calls(self):
        return self.calls("orca-calls")

    def untouched(self, project):
        """Everything that asking must not change: the files, the worktrees and the branches."""
        return (snapshot(project.root, skip=(".git", ".shared_agent")),
                project.git("worktree", "list", "--porcelain"), project.git("for-each-ref"))

    def assert_no_clone(self):
        self.assertEqual(list(helpers.TMP.glob("veto-look-*")), [])

    def age(self, project, seconds):
        """Make every look on record `seconds` older."""
        path = project.root / ".git" / "agent-veto" / "log.jsonl"
        entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        for entry in entries:
            if entry["kind"] == "look":
                at = datetime.fromisoformat(entry["at"]) - timedelta(seconds=seconds)
                entry["at"] = at.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        path.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")


def removal(folder):
    """The command that veto prints to remove the workspace `folder`."""
    return "orca worktree rm --worktree %s --delete-branch" % osutil.quote("path:%s" % folder)
