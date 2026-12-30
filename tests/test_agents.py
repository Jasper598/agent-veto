"""Settings that name any tool, command or OpenAI-compatible API, what veto finds on this computer, and
veto look and veto panel with them (vetolib/config.py, agents.py, look.py, panel.py).

Keys, passwords and addresses with them are put together while the tests run, so this file holds none.
The API is a server on 127.0.0.1.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import helpers
import veto
from look_scene import FILES, PLAN, LookCase, removal
from stand_ins import only_tools, program, program_file
from vetolib import agents, config, look, safe_mode
from vetolib.repo import Attention

KEY = "sk-" + "a1B2c3D4" * 4
SECRET = "VETO_TEST_ADVISER_KEY"  # the variable that the api rows name


def completion(content, reason="stop"):
    return {"choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": reason}]}


class Provider:
    """An OpenAI-compatible server on this computer. It notes every request and gives the replies in turn,
    each (status, headers, body); after the last one, a plain answer."""

    def __init__(self, case, *replies):
        self.requests, replies = [], list(replies)
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                provider.requests.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(body)})
                status, headers, reply = replies.pop(0) if replies else (200, {}, completion("Advice.\n"))
                data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
                self.send_response(status)
                for name, value in {**headers, "Content-Length": str(len(data))}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        case.addCleanup(server.server_close)
        case.addCleanup(server.shutdown)
        self.base = "http://127.0.0.1:%d/v1" % server.server_address[1]

    def message(self, number=0):
        return self.requests[number]["body"]["messages"][0]["content"]


# --- the settings


class Settings(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.project_ = self.project()

    def load(self, **settings):
        self.project_.configure(**settings)
        return config.load(self.project_.repo())

    def refused(self, table, row, *parts):
        with self.assertRaises(Attention) as caught:
            self.load(**{table: [row]})
        for part in parts:
            self.assertIn(part, str(caught.exception))
        return str(caught.exception)

    def test_any_tool_command_or_api_can_be_named(self):
        settings = self.load(
            writers=[{"agent": "opencode", "model": "opencode/deepseek-v4.1-flash-free"}, {"command": "write-it"}],
            advisers=[{"agent": "agy", "model": "gemini-4:high"},
                      {"agent": "codex", "model": "openai/gpt-6#high", "effort": "high"},
                      {"command": "review.sh"},
                      {"api_base": "https://api.deepseek.com", "model": "deepseek/deepseek-flash",
                       "api_key_env": "DEEPSEEK_API_KEY"},
                      {"api_base": "http://127.0.0.1:11434/v1", "model": "qwen3-coder:30b"},
                      {"api_base": "http://[::1]:8000/v1", "model": "local@1"}])
        self.assertEqual([(a.mode, a.agent) for a in settings.writers], [("cli", "opencode"), ("command", "custom")])
        self.assertEqual([(a.mode, a.agent) for a in settings.advisers],
                         [("cli", "antigravity"), ("cli", "codex"), ("command", "custom"), ("api", "api"),
                          ("api", "api"), ("api", "api")])
        self.assertEqual(settings.advisers[3].to_dict(), {
            "mode": "api", "name": "", "role_prompt": "", "agent": "api", "model": "deepseek/deepseek-flash",
            "effort": "", "command": "", "api_base": "https://api.deepseek.com", "api_key_env": "DEEPSEEK_API_KEY"})

    def test_a_row_reaches_its_ai_in_one_way_only(self):
        https = "https://api.example.com/v1"
        for table, row, part in (
                ("writers", {"agent": "claude"}, "writers[1].model is missing"),
                ("writers", {"agent": "api", "model": "m"}, 'writers[1].agent "api" needs api_base'),
                ("writers", {"command": "w", "api_key_env": "A_KEY"}, "only goes with api_base"),
                ("writers", {"command": "w", "api_base": https, "model": "m"}, "both command and api_base"),
                ("writers", {"agent": "claude", "model": "m", "api_base": https}, "writers[1]: agent names a tool"),
                ("writers", {"api_base": https}, "writers[1].model is missing"),
                ("writers", {"api_base": "http://api.example.com/v1", "model": "m"}, "must start with https://"),
                ("advisers", {"command": "c", "api_base": https, "model": "m"}, "both command and api_base"),
                ("advisers", {"agent": "codex", "model": "m", "api_key_env": "A_KEY"}, "only goes with api_base"),
                ("advisers", {"agent": "api", "model": "m"}, 'advisers[1].agent "api" needs api_base'),
                ("advisers", {"agent": "claude", "model": "m", "api_base": https}, "advisers[1]: agent names a tool"),
                ("advisers", {"api_base": https}, "advisers[1].model is missing"),
                ("advisers", {"api_base": "http://api.example.com/v1", "model": "m"}, "must start with https://"),
                ("advisers", {"api_base": "http://127.0.0.2/v1", "model": "m"}, "must start with https://"),
                ("advisers", {"api_base": "https://api.example.com /v1", "model": "m"}, "api_base holds spaces"),
                ("advisers", {"api_base": "https:///v1", "model": "m"}, "advisers[1].api_base names no host"),
                ("advisers", {"api_base": https, "model": "m", "api_key_env": "1KEY"}, "must be the name of an env"),
        ):
            with self.subTest(row=row):
                self.refused(table, row, part)

    def test_a_pasted_key_is_refused_and_never_shown(self):
        token, password = "tok" + "En1" * 8, "pa55" + "w0rd" * 3
        https = "https://api.example.com/v1"
        for table, row, secret, part in (
                ("advisers", {"agent": "codex", "model": KEY}, KEY, "advisers[1].model"),
                ("advisers", {"agent": "codex", "model": "m", "effort": "sk-or-v1-" + "0f" * 32}, "0f0f0f",
                 "advisers[1].effort"),
                ("advisers", {"command": "curl -H 'Authorization: Bearer %s' x" % token}, token, "advisers[1].command"),
                ("advisers", {"api_base": "https://me:%s@api.example.com/v1" % password, "model": "m"}, password,
                 "advisers[1].api_base"),
                ("advisers", {"api_base": https, "model": "m", "api_key_env": KEY}, KEY, "advisers[1].api_key_env"),
                ("writers", {"command": "OPENROUTER_API_KEY=%s writer" % token}, token, "writers[1].command"),
                ("advisers", {"api_base": https, "model": "m", "api_key": token}, token,
                 "advisers[1].api_key is not a setting"),
                ("writers", {"agent": "claude", "model": "m", "password": password}, password,
                 "writers[1].password is not a setting"),
        ):
            with self.subTest(part=part):
                self.assertNotIn(secret, self.refused(table, row, part, "api_key_env"))

    def test_a_missing_key_blocks_nothing_and_no_test_run_sees_the_keys(self):
        project = self.project_
        project.configure(advisers=[{"api_base": "https://api.example.com/v1", "model": "m", "api_key_env": SECRET}],
                          test=[helpers.python_command(
                              "import os, sys; sys.exit(bool(os.environ.get('%s')) or "
                              "os.environ.get('VETO_TEST_OTHER') != 'kept')" % SECRET)])
        config.load(project.repo())  # the variable is not set here, and nothing minds
        project.start_version()
        project.work("login", {"login.py": "L = 1\n"})
        with mock.patch.dict(os.environ, {SECRET: "placeholder", "VETO_TEST_OTHER": "kept"}):
            done = project.veto("merge", "login")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_saving_the_roles_keeps_every_other_setting(self):
        project = self.project_
        project.configure(test=["make test"], setup=["make deps"], test_minutes=12.5, secrets_ok=["fakes/**"],
                          generated=["*.min.js"])
        repo = project.repo()
        saved = config.save_roles(
            repo, language="简体中文",
            writers=[{"mode": "command", "agent": "custom", "model": "", "effort": "", "api_base": "",
                      "command": 'write-it "$VETO_PROMPT_FILE"', "api_key_env": ""}],
            advisers=[{"agent": "codex", "model": "gpt-x"}, {"api_base": "http://localhost:1/v1", "model": "m"}])
        self.assertEqual(saved, config.load(repo))
        self.assertEqual((saved.base, saved.setup, saved.test, saved.test_minutes, saved.secrets_ok, saved.generated),
                         ("main", ["make deps"], ["make test"], 12.5, ["fakes/**"], ["*.min.js"]))
        self.assertEqual(saved.language, "简体中文")
        self.assertEqual([(a.mode, a.agent, a.model, a.command) for a in saved.writers],
                         [("command", "custom", "", 'write-it "$VETO_PROMPT_FILE"')])
        self.assertEqual([a.mode for a in saved.advisers], ["cli", "api"])
        again = config.save_roles(repo, writers=saved.writers, advisers=[a.to_dict() for a in saved.advisers])
        self.assertEqual(again, saved)  # without a language, the one there stays
        before = (project.root / config.PATH).read_bytes()
        for writers, advisers in (([], saved.advisers), (saved.writers, [{"agent": "codex"}]),
                                  (saved.writers, [{"mode": "api", "agent": "codex", "model": "m"}]),
                                  (saved.writers, [{"agent": "codex", "model": KEY}])):
            with self.subTest(advisers=len(advisers)), self.assertRaises(Attention):
                config.save_roles(repo, writers=writers, advisers=advisers)
            self.assertEqual((project.root / config.PATH).read_bytes(), before)


# --- what is found on this computer


ORCA_CATALOG = r'''
import json, sys, time
from pathlib import Path

here = Path(__file__).resolve().parent
args = sys.argv[1:]
what = json.loads((here / "catalog.json").read_text(encoding="utf-8"))
if what["hangs"]:
    time.sleep(60)
for command, result in what["replies"]:
    if args[:len(command)] == command:
        print(json.dumps({"ok": True, "result": result}))
        sys.exit(0)
sys.exit("unexpected: %s" % args)
'''


class Catalog(helpers.TestCase):
    def setUp(self):
        super().setUp()
        self.fakes = self.folder / "fakes"
        self.fakes.mkdir()
        path = only_tools(self.fakes)
        program(self.fakes, "orca", ORCA_CATALOG)
        program(self.fakes, "opencode",
                'print("opencode/big-pickle\\nWarning: this line names no model\\ndeepseek/deepseek-flash")\n')
        environment = {name: value for name, value in os.environ.items()
                       if not (name.startswith("ORCA_") or name.endswith("_API_KEY"))}
        environment.update(PATH=path, ORCA_CLI_COMMAND=str(program_file(self.fakes, "orca")),
                           ORCA_AGENT_SESSION_ID="session-1")
        patch = mock.patch.dict(os.environ, environment, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def orca_says(self, project, hangs=False):
        claude = {"agent": "claude", "models": [
            {"id": "claude-sonnet-5-6", "label": "Sonnet", "efforts": [{"value": "low"}, {"value": "high"}]},
            {"id": "claude-opus-5-6", "isDefault": True, "defaultEffort": "high"}]}
        (self.fakes / "catalog.json").write_text(json.dumps({"hangs": hangs, "replies": [
            [["repo", "list"], {"repos": [{"id": "repo-1", "path": str(project.root)}]}],
            [["agent", "installed"], {"agents": [{"id": "claude", "name": "Claude"},
                                                 {"id": "opencode2", "name": "OpenCode 2"}]}],
            [["agent", "models"], [claude]]]}), encoding="utf-8")

    def test_what_orca_and_the_tools_say_is_put_together(self):
        project = self.project()
        self.orca_says(project)
        with mock.patch.dict(os.environ, DEEPSEEK_API_KEY=KEY):
            catalog = agents.discover_catalog(project.repo())
        self.assertTrue(catalog["in_orca"])
        found = {entry["agent"]: entry for entry in catalog["installed"]}
        self.assertEqual({agent: (e["where"], e["can_advise_orca"], e["can_advise_local"], e["can_write"])
                          for agent, e in found.items()},
                         {"claude": ("orca", True, False, True), "opencode": ("cli", False, True, True),
                          "opencode2": ("orca", True, False, True)})
        self.assertEqual(found["claude"]["models"], [  # Orca's default first
            {"id": "claude-opus-5-6", "label": "claude-opus-5-6", "efforts": [], "default_effort": "high"},
            {"id": "claude-sonnet-5-6", "label": "Sonnet", "efforts": ["low", "high"], "default_effort": ""}])
        self.assertEqual([m["id"] for m in found["opencode"]["models"]],
                         ["opencode/big-pickle", "deepseek/deepseek-flash"])
        self.assertEqual(found["opencode2"]["models"], [])
        templates = {template["id"]: template for template in catalog["api_templates"]}
        self.assertEqual(list(templates), ["deepseek", "glm", "qwen", "kimi", "openrouter", "ollama"])
        self.assertEqual([templates[name]["env_present"] for name in ("deepseek", "glm", "ollama")],
                         [True, False, True])
        for template in templates.values():
            self.assertIsNone(config.api_base_problem(template["api_base"]), template)
        self.assertNotIn(KEY, json.dumps(catalog))

    def test_an_orca_that_hangs_is_left_out(self):
        project = self.project()
        self.orca_says(project, hangs=True)
        started = time.monotonic()
        with mock.patch.object(agents, "ORCA_TIMEOUT", 0.5):
            catalog = agents.discover_catalog(project.repo())
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual((catalog["in_orca"], [e["agent"] for e in catalog["installed"]]), (False, ["opencode"]))


# --- veto look


OPENCODE = r'''
import json, sys
from pathlib import Path

sys.stdin.reconfigure(encoding="utf-8")  # as veto writes it, on Windows too
here = Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "opencode.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": args, "stdin": sys.stdin.read()}) + "\n")
model = args[args.index("-m") + 1]
if "fails" in model:
    print("half an answer")
    sys.exit("model unavailable")
print("Advice from opencode %s" % model)
'''

COMMAND = r'''
import json, os, sys
from pathlib import Path

sys.stdin.reconfigure(encoding="utf-8")  # as veto writes it, on Windows too
here = Path(__file__).resolve().parent
told = ("VETO_MODEL", "VETO_EFFORT", "VETO_REPO_DIR", "VETO_OUTPUT_FILE", "VETO_TEST_OTHER")
with open(here / "command.jsonl", "a", encoding="utf-8") as log:
    # Of the environment only the names are noted, and what the test set or veto told it: others may be secrets.
    log.write(json.dumps({"stdin": sys.stdin.read(), "names": sorted(os.environ),
                          "env": {name: os.environ.get(name) for name in told}, "cwd": os.getcwd(),
                          "prompt": Path(os.environ["VETO_PROMPT_FILE"]).read_text(encoding="utf-8"),
                          "files": os.listdir(".")}) + "\n")
how = os.environ["VETO_MODEL"]
if how == "writes":
    Path(os.environ["VETO_OUTPUT_FILE"]).write_text("Written into the file.\n", encoding="utf-8")
    print("and something said on the side")
elif how == "prints":
    print("Printed.")
elif how == "fails":
    Path(os.environ["VETO_OUTPUT_FILE"]).write_text("half", encoding="utf-8")
    sys.exit(3)
'''

# An Orca that can also make and name a workspace before an agent is started in it.
ORCA_WITH_WORKTREES = r'''
import json, sys
from pathlib import Path

here = Path(__file__).resolve().parent
args = sys.argv[1:]
orca = json.loads((here / "orca.json").read_text(encoding="utf-8"))
with open(here / "orca-calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": args}) + "\n")
if args[:2] == ["repo", "list"]:
    print(json.dumps({"ok": True, "result": {"repos": orca["repos"]}}))
elif args[:2] == ["worktree", "create"]:
    path = here / ("made workspace %d" % len(list(here.glob("made workspace *"))))
    path.mkdir()
    print(json.dumps({"ok": True, "result": {"worktree": {"id": "repo-1::%s" % path, "path": str(path)}}}))
elif args[:2] == ["worktree", "set"]:
    print(json.dumps({"ok": True, "result": {}}))
elif args[:2] == ["orchestration", "worker-start"] and orca["starts"] == ["fail"]:
    print(json.dumps({"ok": False, "error": {"code": "x", "message": "the agent did not come up"}}))
    sys.exit(1)
elif args[:2] == ["orchestration", "worker-start"]:
    print(json.dumps({"ok": True, "result": {"dispatchId": "ctx_1", "state": "ready"}}))
else:
    sys.exit("unexpected: %s" % args)
'''


class Asking(LookCase):
    def setUp(self):
        super().setUp()
        os.environ[SECRET] = KEY  # LookCase puts the environment back

    def asked(self, *advisers):
        """A project whose advisers are these rows, with a plan of v1."""
        project = self.project(FILES)
        project.configure(advisers=list(advisers), test=["exit 0"], generated=["*.lock"])
        project.write(".shared_agent/plans/v1.md", PLAN)
        return project

    def api(self, provider, **row):
        return {"api_base": provider.base, "model": "reviewer", "api_key_env": SECRET, **row}

    def answer(self, project, name="plan-1"):
        return (self.looks_folder(project) / (name + ".md")).read_text(encoding="utf-8")

    def assert_no_answer(self, project, out, why):
        self.assertIn(why, out)
        self.assertIn("veto look plan v1 --next asks the next adviser", out)
        self.assertNotIn(KEY, out)
        self.assertEqual([path.name for path in self.looks_folder(project).iterdir()], ["plan-1.task.md"])
        self.assertFalse((project.root / ".git/agent-veto/safe-mode.json").exists())

    def test_an_api_adviser_gets_the_task_and_the_changes(self):
        provider = Provider(self)
        project = self.asked(self.api(provider))
        project.start_version()
        self.merge(project, "search", {"search.py": "SEARCH = 1\n", "search.lock": "GENERATED = 1\n"})
        before = self.untouched(project)
        out = self.look(project, "code", "v1")
        [request] = provider.requests
        self.assertEqual((request["path"], request["headers"]["Authorization"]),
                         ("/v1/chat/completions", "Bearer " + KEY))
        self.assertEqual(sorted(request["body"]), ["messages", "model"])  # no effort, none sent
        message = provider.message()
        self.assertTrue(message.startswith(self.task(project, "code-1")), message[:300])
        for part in ("search work", "diff --git a/search.py b/search.py", "+SEARCH = 1"):
            self.assertIn(part, message)
        self.assertNotIn("GENERATED", message)
        self.assertEqual(self.answer(project, "code-1"), "Advice.\n")
        part = self.record(project)[-1]["parts"][0]
        self.assertEqual((part["mode"], part["adviser_index"], part["files"], part["generated"]),
                         ("api", 0, None, ["*.lock"]))
        self.assertNotIn(KEY, out + json.dumps(self.record(project)))
        self.assert_no_clone()
        self.assertEqual(self.untouched(project), before)
        self.assertEqual(self.calls(), [])

    def test_a_feature_of_generated_files_only_sends_no_diff(self):
        provider = Provider(self)
        project = self.asked(self.api(provider))
        project.start_version()
        self.merge(project, "search", {"search.lock": "GENERATED = 1\n"})
        self.merge(project, "login", {"login.py": "LOGIN = 1\n"})
        self.look(project, "code", "v1", "--feature", "search=search", "--feature", "login=login")
        search, login = sorted((provider.message(n) for n in range(2)), key=lambda text: "+LOGIN" in text)
        self.assertIn("(none — all changed files in this feature matched generated patterns)", search)
        self.assertIn("(no non-generated files changed in this feature)", search)
        self.assertNotIn("diff --git", search)
        self.assertIn("+LOGIN = 1", login)
        self.assertNotIn("GENERATED", login)
        self.assertEqual([p["files"] for p in self.record(project)[-1]["parts"]], [[], ["login.py"]])

    def test_a_long_diff_is_cut_off_and_says_how_much(self):
        provider = Provider(self)
        project = self.asked(self.api(provider))
        project.start_version()
        self.merge(project, "big", {"a.txt": "line\n" * 30000, "b.txt": "B\n"})
        self.look(project, "code", "v1")
        message = provider.message()
        self.assertRegex(message, r"\[diff truncated at 120 KB; 1 more files and \d+ more bytes omitted\]")
        self.assertLess(len(message.encode()), look.DIFF_LIMIT + 10000)

    def test_next_goes_on_to_the_adviser_after_even_with_the_same_model(self):
        first, second = Provider(self, (500, {}, b"overloaded")), Provider(self)
        project = self.asked(self.api(first), self.api(second))
        self.assertIn("the API answered 500", self.look(project, "plan", "v1", code=2))
        self.look(project, "plan", "v1", "--next")
        self.assertEqual((len(first.requests), len(second.requests)), (1, 1))
        self.assertEqual(self.record(project)[-1]["parts"][0]["adviser_index"], 1)

    def test_next_after_orca_asks_an_api_about_the_same_range_without_the_orca_line(self):
        provider = Provider(self)
        project = self.asked({"agent": "codex", "model": "gpt-x"}, self.api(provider))
        project.start_version()
        self.merge(project, "search", {"search.py": "SEARCH = 1\n"})
        looked_at = project.rev()
        self.in_orca(project, "refused")
        self.look(project, "code", "v1", code=2)
        self.assertIn("Write your whole answer to the file", self.task(project, "code-1"))
        self.merge(project, "later", {"later.py": "LATER = 1\n"})
        project.write(".shared_agent/plans/v1.md", "Another plan.\n")
        self.look(project, "code", "v1", "--next")
        message = provider.message()
        for part in ("Write your whole answer", "Another plan", "LATER"):
            self.assertNotIn(part, message)
        self.assertIn("+SEARCH = 1", message)
        entry = self.record(project)[-1]
        self.assertEqual((entry["main"], entry["parts"][0]["mode"]), (looked_at, "api"))
        self.assertEqual(self.answer(project, "code-2"), "Advice.\n")

    def test_a_request_that_fails_gives_no_answer_and_no_safe_mode(self):
        elsewhere = Provider(self)
        for reply, why in (
                ((500, {}, b"boom"), "the API answered 500"),
                ((401, {}, {"error": {"message": "Incorrect API key provided: " + KEY}}), "key provided: ***"),
                ((302, {"Location": elsewhere.base + "/chat/completions"}, b""), "redirects are disabled"),
                ((200, {}, completion("Half an ans", "length")), "cut off (finish_reason length)"),
                ((200, {}, completion("  \n")), "empty answer"),
                ((200, {}, b"<html>busy</html>"), "no answer that veto can read"),
        ):
            with self.subTest(why=why):
                project = self.asked(self.api(Provider(self, reply)))
                self.assert_no_answer(project, self.look(project, "plan", "v1", code=2), why)
        self.assertEqual(elsewhere.requests, [])  # the key went nowhere else
        closed = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        closed.server_close()
        project = self.asked({"api_base": "http://127.0.0.1:%d/v1" % closed.server_address[1], "model": "m"})
        refused = "WinError 10061" if helpers.WINDOWS else "Connection refused"
        self.assert_no_answer(project, self.look(project, "plan", "v1", code=2), refused)
        del os.environ[SECRET]
        provider = Provider(self)
        project = self.asked(self.api(provider))
        self.assert_no_answer(project, self.look(project, "plan", "v1", code=2),
                              "Environment variable %s is not set for adviser reviewer" % SECRET)
        self.assertEqual(provider.requests, [])

    def test_an_api_that_refuses_reasoning_effort_is_asked_again_without_it(self):
        parts = [{"type": "text", "text": "Advice "}, {"type": "text", "text": "in parts."}]
        provider = Provider(self, (400, {}, {"error": {"message": "Unknown parameter: reasoning_effort"}}),
                            (200, {}, completion(parts)))
        project = self.asked(self.api(provider, effort="high"))
        self.look(project, "plan", "v1")
        self.assertEqual([r["body"].get("reasoning_effort") for r in provider.requests], ["high", None])
        self.assertEqual(self.answer(project), "Advice in parts.")

    def test_opencode_is_asked_on_this_computer(self):
        program(self.fakes, "opencode", OPENCODE)
        project = self.asked({"agent": "opencode", "model": "deepseek/deepseek-flash", "effort": "max"})
        self.look(project, "plan", "v1")
        [call] = self.calls("opencode")
        self.assertEqual(call["argv"], ["run", "--standalone", "--archived", "-m", "deepseek/deepseek-flash#max"])
        self.assertEqual(call["stdin"], self.task(project, "plan-1"))
        self.assertEqual(self.answer(project), "Advice from opencode deepseek/deepseek-flash#max\n")
        project = self.asked({"agent": "opencode", "model": "x/fails"})
        self.assert_no_answer(project, self.look(project, "plan", "v1", code=2),
                              "opencode ended with 1: model unavailable")

    def test_a_command_of_ones_own_answers_in_its_file_or_on_standard_output(self):
        (self.fakes / "review.py").write_text(COMMAND, encoding="utf-8")
        command = helpers.command(sys.executable, "-B", self.fakes / "review.py")
        provider = Provider(self)  # only for its key, which the command must not see
        for how, answer, why in (("writes", "Written into the file.\n", None), ("prints", "Printed.\n", None),
                                 ("fails", None, "the command ended with 3"),
                                 ("silent", None, "the command gave no answer")):
            with self.subTest(how=how):
                project = self.asked({"command": command, "model": how, "effort": "low"}, self.api(provider))
                with mock.patch.dict(os.environ, VETO_TEST_OTHER="kept"):
                    out = self.look(project, "plan", "v1", code=0 if answer else 2)
                call = self.calls("command")[-1]
                task = self.task(project, "plan-1")
                self.assertEqual((call["stdin"], call["prompt"]), (task, task))
                env = call["env"]
                self.assertEqual((env["VETO_MODEL"], env["VETO_EFFORT"], env["VETO_REPO_DIR"]),
                                 (how, "low", call["cwd"]))
                self.assertEqual(env["VETO_OUTPUT_FILE"], str(self.looks_folder(project) / "plan-1.md.part"))
                self.assertEqual((SECRET in call["names"], "ORCA_CLI_COMMAND" in call["names"],
                                  env["VETO_TEST_OTHER"]), (False, False, "kept"))
                self.assertIn("readme.txt", call["files"])  # in a checkout
                if answer:
                    self.assertEqual(self.answer(project), answer)
                else:
                    self.assert_no_answer(project, out, why)
                self.assert_no_clone()
        self.assertEqual(provider.requests, [])

    def test_a_tool_that_only_orca_can_start_is_never_replaced_by_another(self):
        for agent, named in (("agy", "antigravity"), ("cursor", "cursor")):
            project = self.asked({"agent": agent, "model": "m"})
            out = self.look(project, "plan", "v1", code=2)
            self.assert_no_answer(project, out, "%s can only be asked inside Orca" % named)
        self.assertEqual(self.calls(), [])  # neither codex nor claude

    def test_without_an_effort_none_is_given(self):
        for agent in ("codex", "claude"):
            self.look(self.asked({"agent": agent, "model": "answers"}), "plan", "v1")
        codex, claude = self.calls()
        self.assertNotIn("-c", codex["argv"])
        self.assertNotIn("--effort", claude["argv"])
        project = self.asked({"agent": "codex", "model": "answers"})
        self.in_orca(project)
        self.look(project, "plan", "v1")
        [start] = self.orca_calls()
        self.assertNotIn("--effort", start["argv"])

    def test_in_orca_opencode_gets_its_workspace_before_it_is_started(self):
        program(self.fakes, "orca", ORCA_WITH_WORKTREES)
        for number, how in enumerate(("ok", "fail")):
            with self.subTest(how=how):
                project = self.asked({"agent": "opencode", "model": "opencode/big-pickle"})
                self.in_orca(project, how)
                (self.fakes / "orca-calls.jsonl").unlink(missing_ok=True)
                out = self.look(project, "plan", "v1", code=0 if how == "ok" else 2)
                workspace = str(self.fakes / ("made workspace %d" % number))
                _, create, named, start = [call["argv"] for call in self.orca_calls()]
                self.assertEqual(create, [
                    "worktree", "create", "--environment", "local", "--repo", "id:repo-1", "--name", "look-v1-plan-1",
                    "--base-branch", project.rev(), "--setup", "skip", "--json"])
                self.assertEqual(named, [
                    "worktree", "set", "--environment", "local", "--worktree", "path:" + workspace, "--display-name",
                    "Look: v1 plan · opencode/big-pickle", "--json"])
                self.assertEqual(start, [
                    "orchestration", "worker-start", "--environment", "local", "--worktree", "path:" + workspace,
                    "--agent", "opencode", "--model", "opencode/big-pickle", "--task-title", "Look: v1 plan",
                    "--spec-file", str(self.looks_folder(project) / "plan-1.task.md"), "--json"])
                self.assertEqual([e["parts"][0]["workspace"] for e in self.record(project)],
                                 [None, workspace, workspace])  # on record before the agent is started
                if how == "ok":
                    self.assertIn("Once its points are passed on: " + removal(workspace), out)
                else:
                    self.assertIn("Orca did not start the adviser for the plan of v1: the agent did not come up", out)
                    self.assertIn("Orca left a workspace behind. Remove it: " + removal(workspace), out)


class Rotation(unittest.TestCase):
    def test_a_record_of_an_older_veto_is_found_by_its_adviser(self):
        advisers = [config.Agent("codex", "a", "high"), config.Agent("claude", "b", "high")]
        for agent, model, after in (("codex", "a", 1), ("claude", "b", 0), ("gone", "x", 0)):
            self.assertEqual(look._next_index(advisers, {"agent": agent, "model": model, "effort": "high"}), after)


# --- veto panel


class Panel(helpers.TestCase):
    def test_its_options_are_not_shortened_and_the_port_is_a_number(self):
        project = self.project()
        for args in (("--port", "65536"), ("--port", "-1"), ("--port", "8_0"), ("--po", "1"), ("--no-o",)):
            done = project.veto("panel", *args)
            self.assertEqual(done.returncode, 2, args)
            self.assertIn("usage:", done.stderr)

    def test_it_opens_in_safe_mode(self):
        project = self.project()
        safe_mode.enter(project.repo(), "merge", ValueError("broken"))
        # It serves until Ctrl+C, so it gets one as soon as it has said that it listens.
        process = subprocess.Popen(
            [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "panel", "--no-open"], cwd=project.root,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, **helpers.to_be_stopped())
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        watchdog = threading.Timer(60, process.kill)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        said = ""
        for line in iter(process.stdout.readline, ""):
            said += line
            if line.startswith("Press Ctrl+C"):
                break
        helpers.interrupt(process)
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, said + out + err)
        self.assertIn("veto is in safe mode", said)

    def test_a_fault_in_it_shuts_no_door(self):
        project = self.project()
        with mock.patch.object(veto.panel, "cmd_panel", side_effect=ValueError("the page broke")) as page, \
                contextlib.redirect_stderr(io.StringIO()) as said:
            code = veto.main(["-C", str(project.root), "panel", "--port", "8123", "--no-open"])
        self.assertEqual(code, 2)
        self.assertIn("the page broke", said.getvalue())
        self.assertEqual(page.call_args.kwargs, {"port": 8123, "open_browser": False})
        self.assertFalse((project.root / ".git/agent-veto/safe-mode.json").exists())


if __name__ == "__main__":
    unittest.main()
