"""veto panel (vetolib/panel.py): a page on this computer with how the project stands, where the owner
chooses who writes and who gives advice.

The real server runs on 127.0.0.1 on a free port. Keys are put together while the tests run, so this file
holds none.
"""

import contextlib
import http.client
import io
import json
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import unittest
from unittest import mock
from urllib.parse import urlsplit

import helpers
import merge_helpers
from merge_helpers import WAIT, good
from stand_ins import script
from vetolib import agents, config, door, panel, safe_mode, status
from vetolib.repo import Attention

KEY = "sk-" + "a1B2c3D4" * 4
CATALOG = {"in_orca": False, "installed": [], "api_templates": []}
WRITER = {"mode": "cli", "agent": "claude", "model": "some-model"}
ADVISER = {"mode": "api", "agent": "api", "api_base": "https://api.example.invalid/v1", "model": "m"}
ROLES = {"writers": [WRITER], "advisers": [ADVISER]}


class PanelCase(merge_helpers.ShopCase):
    def serve(self, project, open_browser=False):
        """veto panel of `project`, as the command runs it, in a thread until the test ends. Returns the
        server, with what the command printed as `printed`."""
        started, serve_forever = queue.Queue(), panel.Panel.serve_forever

        def serving(server, *args):
            started.put(server)
            serve_forever(server, *args)

        with mock.patch.object(panel.Panel, "serve_forever", serving), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            thread = threading.Thread(target=panel.cmd_panel, args=(project.repo(),),
                                      kwargs={"port": 0, "open_browser": open_browser}, daemon=True)
            thread.start()
            server = started.get(timeout=WAIT)
        self.addCleanup(thread.join, WAIT)
        self.addCleanup(server.shutdown)  # cleanups run last first
        server.printed = printed.getvalue()
        return server

    def ask(self, port, path, method="GET", headers=None, body=None):
        """(status, headers, text) of one request. The Host header is that of the server if none is given."""
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT)) as connection:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.headers, response.read().decode()

    def status(self, server):
        code, _, text = self.ask(server.port, "/api/status", headers={"X-Veto-Token": server.token})
        self.assertEqual(code, 200, text)
        return json.loads(text)

    def save(self, server, data, headers=None):
        """What the page sends to save the roles."""
        sent = {"X-Veto-Token": server.token, "Origin": "http://127.0.0.1:%d" % server.port,
                "Content-Type": "application/json", **(headers or {})}
        return self.ask(server.port, "/api/config", "POST", sent,
                        data if isinstance(data, bytes) else json.dumps(data).encode())


class ThePage(helpers.TestCase):
    def test_every_choice_is_made_from_a_real_list(self):
        page = panel.PAGE.decode()
        self.assertNotRegex(page, r'(?i)datalist|<input[^>]*\slist=|[{,]\s*"?list"?\s*:|setAttribute\("list"')
        self.assertIn('el("select"', page)
        for words in ("✏️ 手填其他工具 / Custom...", "✏️ 手填其他模型 / Custom model...", "✏️ 手填 / Custom...",
                      "默认 / Default", "自定义兼容接口 / Custom URL"):
            self.assertIn(words, page)

    @unittest.skipUnless(shutil.which("node"), "node is not installed, so the script of the page is not read")
    def test_the_script_of_the_page_has_no_syntax_errors(self):
        script_file = self.folder / "page.js"
        script_file.write_text(re.search(r"(?s)<script>(.*)</script>", panel.PAGE.decode())[1], encoding="utf-8")
        done = subprocess.run([shutil.which("node"), "--check", str(script_file)], capture_output=True,
                              encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, done.stderr)


class OnlyTheOwner(PanelCase):
    def test_the_printed_link_is_the_way_in(self):
        project, opened = self.shop(), queue.Queue()

        def no_browser(url):
            opened.put(url)
            raise OSError("there is no browser here")

        with mock.patch.object(panel.webbrowser, "open", no_browser):
            server = self.serve(project, open_browser=True)
            link = opened.get(timeout=WAIT)
        self.assertEqual(link, "http://127.0.0.1:%d/?token=%s" % (server.port, server.token))
        self.assertEqual(server.printed, "veto panel: %s\nPress Ctrl+C to stop veto panel.\n" % link)
        self.assertGreaterEqual(len(server.token), 32)
        with self.assertRaisesRegex(Attention, "cannot listen on 127.0.0.1:%d: .*--port" % server.port):
            panel.cmd_panel(project.repo(), port=server.port, open_browser=False)

        for path in ("/", "/index.html", "/?token=", "/?token=wrong", "/?token=%s1" % server.token):
            self.assertEqual(self.ask(server.port, path)[0], 403, path)
        code, headers, page = self.ask(server.port, "/index.html?token=" + server.token)
        self.assertEqual((code, headers["Cache-Control"]), (200, "no-store"))
        self.assertEqual(headers["Content-Security-Policy"],
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; img-src 'self' data:")
        self.assertIn('history.replaceState(null, "", "/")', page)  # the key leaves the address bar

        with mock.patch.object(agents, "discover_catalog", return_value=CATALOG) as looked:
            for path in ("/api/status", "/api/catalog"):
                for sent in ({}, {"X-Veto-Token": "wrong"}, {"X-Veto-Token": server.token + "1"}):
                    code, _, text = self.ask(server.port, path, headers=sent)
                    self.assertEqual((code, json.loads(text)), (403, {"ok": False, "error": "forbidden"}), path)
                # A link is not enough for the data: the key has to come in the header.
                self.assertEqual(self.ask(server.port, path + "?token=" + server.token)[0], 403, path)
            self.assertEqual(looked.call_count, 0)
            code, _, text = self.ask(server.port, "/api/catalog", headers={"X-Veto-Token": server.token})
        self.assertEqual((code, json.loads(text)), (200, {"ok": True, **CATALOG}))

    def test_other_names_and_other_websites_are_refused(self):
        project = self.shop()
        server = self.serve(project)
        settings = (project.root / ".shared_agent/config.toml").read_bytes()
        own, key = "127.0.0.1:%d" % server.port, {"X-Veto-Token": server.token}
        for host in ("evil.invalid", "evil.invalid:%d" % server.port, "127.0.0.1", "127.0.0.1:1"):
            for path in ("/?token=" + server.token, "/api/status"):
                self.assertEqual(self.ask(server.port, path, headers={**key, "Host": host})[0], 403, host)
            self.assertEqual(self.save(server, ROLES, {"Host": host})[0], 403, host)
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", server.port, timeout=WAIT)) as twice:
            twice.putrequest("GET", "/api/status", skip_host=True)
            for name, value in (("Host", own), ("Host", "evil.invalid"), ("X-Veto-Token", server.token)):
                twice.putheader(name, value)
            twice.endheaders()
            self.assertEqual(twice.getresponse().status, 403)
        local = "localhost:%d" % server.port
        self.assertEqual(self.ask(server.port, "/api/status", headers={**key, "Host": local})[0], 200)

        body, here = json.dumps(ROLES).encode(), {"Origin": "http://" + own}
        for sent in (key, {**key, "Origin": "null"}, {**key, "Origin": "http://evil.invalid"},
                     {**key, "Origin": "https://" + own}, {**key, "Origin": "http://127.0.0.1:1"},
                     here, {**here, "X-Veto-Token": "wrong"}):
            self.assertEqual(self.ask(server.port, "/api/config", "POST", sent, body)[0], 403, sent)
        self.assertEqual((project.root / ".shared_agent/config.toml").read_bytes(), settings)

    def test_the_key_is_written_nowhere(self):
        server = self.serve(self.shop())
        link = "/?token=" + server.token
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.ask(server.port, link)
            self.ask(server.port, "/nothing" + link)
            self.ask(server.port, link, "PUT")  # http.server would log what it does not support
            with socket.create_connection(("127.0.0.1", server.port), timeout=WAIT) as raw:
                raw.sendall(("GET %s HTTP/9\r\n\r\n" % link).encode())  # and what it cannot read
                raw.recv(65536)
            with mock.patch.object(panel._Request, "do_GET", side_effect=RuntimeError(link)), \
                    self.assertRaises((http.client.HTTPException, ConnectionError)):
                self.ask(server.port, link)
        self.assertEqual(said.getvalue(), "veto panel: a request failed: RuntimeError\n")

    def test_the_command_serves_until_ctrl_c(self):
        process = subprocess.Popen(
            [sys.executable, str(helpers.SKILL / "scripts" / "veto.py"), "panel", "--no-open"],
            cwd=self.shop().root, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, **helpers.to_be_stopped())
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        watchdog = threading.Timer(WAIT, process.kill)  # a line that never comes must not hang the test
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        link = urlsplit(process.stdout.readline().partition("veto panel: ")[2].strip())
        self.assertEqual(process.stdout.readline(), "Press Ctrl+C to stop veto panel.\n")
        self.assertEqual(self.ask(link.port, "/?" + link.query)[0], 200)
        helpers.interrupt(process)
        out, err = process.communicate(timeout=WAIT)
        self.assertEqual((process.returncode, out), (0, "\nveto panel stopped.\n"), err)
        self.assertNotIn(link.query.partition("=")[2], err)


class Polling(PanelCase):
    def test_asking_how_things_stand_changes_nothing(self):
        project = self.shop()
        old, new = project.rev(), project.work("x", good("x"))
        project.state().hand_in("x", new)
        # A move that veto approved and has not written down yet: veto status would write it now.
        project.state().approve(old, new, branches=["x"], tested=True, owner=None, answer=None, outside=False)
        project.git("merge", "--quiet", "--ff-only", "x")
        left = self.folder / "left over"  # a checkout that a merge did not live to remove: the next one does
        left.mkdir()
        note = project.write(".git/agent-veto/checkouts/merge-0000", json.dumps({"path": str(left)}))
        record = project.root / ".git/agent-veto/log.jsonl"
        before = record.read_bytes()
        server = self.serve(project)
        with mock.patch.object(door, "settle", side_effect=AssertionError("settles the door")), \
                mock.patch.object(door, "probe", side_effect=AssertionError("tries the door")):
            for _ in range(3):
                found = self.status(server)
        self.assertEqual((found["errors"], found["busy"]), ([], False))
        self.assertEqual((found["door"]["ok"], found["door"]["state"]), (True, "unrecorded"))
        self.assertEqual(found["main"]["commit"], new)
        self.assertEqual(record.read_bytes(), before)
        self.assertEqual((note.exists(), left.is_dir()), (True, True))
        with project.state().lock():  # as veto merge does while it tests
            self.assertTrue(self.status(server)["busy"])
        self.assertFalse(self.status(server)["busy"])

    def test_what_a_branch_wrote_reaches_the_page_as_text_only(self):
        project = self.shop()
        markup = "<script>alert(1)</script>"
        check = "print(%r)\nprint('sk-' + 'a1B2c3D4' * 4)\nassert False\n" % markup
        project.work("broken", {"check_broken.py": check}, markup)
        self.merge(project, "broken", code=1)
        refusal = [entry for entry in project.state().entries() if entry["kind"] == "back"][-1]
        self.assertIn(KEY, (project.root / refusal["log"]).read_text(encoding="utf-8", errors="replace"))
        fields = {name: value for name, value in refusal.items() if name not in ("kind", "at")}
        project.state().append("back", **{**fields, "detail": [markup]})
        server = self.serve(project)
        code, headers, text = self.ask(server.port, "/api/status", headers={"X-Veto-Token": server.token})
        self.assertEqual((code, headers["Content-Type"], headers["X-Content-Type-Options"]),
                         (200, "application/json", "nosniff"))
        back, = json.loads(text)["sent_back"]
        self.assertEqual(back["detail"], [markup])
        self.assertIn(markup, back["log_tail"])
        self.assertIn("***", back["log_tail"])
        self.assertNotIn(KEY, text)
        page = self.ask(server.port, "/?token=" + server.token)[2]
        self.assertNotIn("alert(1)", page)  # the page holds nothing of the project: its script asks for it
        self.assertEqual(re.findall(r"innerHTML|insertAdjacentHTML|outerHTML|document\.write|\beval\(|"
                                    r"new Function|DOMParser|createContextualFragment", page), [])

    def test_a_key_in_a_command_of_the_settings_does_not_reach_the_page(self):
        project = self.project()
        line = "echo " + KEY
        project.configure(setup=[line], test=[line], fast_test=[line])
        server = self.serve(project)
        code, _, text = self.ask(server.port, "/api/status", headers={"X-Veto-Token": server.token})
        self.assertEqual(code, 200, text)
        self.assertNotIn(KEY, text)
        shown = json.loads(text)["config"]
        for name in ("setup", "test", "fast_test"):
            self.assertIn("***", shown[name][0], name)

    def test_it_answers_when_things_are_wrong(self):
        project = self.shop()
        server = self.serve(project)

        def told():
            self.assertEqual(self.ask(server.port, "/?token=" + server.token)[0], 200)
            found = self.status(server)
            self.assertEqual(found["errors"], [])
            return found

        settings = project.root / ".shared_agent/config.toml"
        usable = settings.read_text(encoding="utf-8")
        settings.write_text("test = [", encoding="utf-8")
        found = told()
        self.assertIsNone(found["config"])
        self.assertIn(".shared_agent/config.toml cannot be read", found["config_error"])
        self.assertFalse(found["config_readable"])  # nothing of it could be kept: the page saves nothing
        settings.write_text(usable.replace('base = "main"', 'base = "other"'), encoding="utf-8")
        found = told()
        self.assertEqual((found["config"], found["config_readable"]), (None, True))  # saving can put this right
        self.assertIn('base is "other"', found["config_error"])
        settings.write_text(usable, encoding="utf-8")

        hook = project.root / ".git/hooks/reference-transaction"
        script(hook, "exit 0\n")
        found = told()
        self.assertEqual((found["door"]["ok"], found["door"]["state"]), (False, "foreign"))
        self.assertIn(str(hook), found["door"]["detail"])
        self.assertEqual(hook.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")  # the panel writes no hook
        hook.unlink()
        self.assertEqual(told()["door"]["state"], "missing")
        self.assertFalse(hook.exists())
        shutil.copy(helpers.SKILL / "hooks" / "reference-transaction", hook)

        project.write("new.txt", "new\n")
        project.git("add", "new.txt")
        project.unguarded("commit", "--quiet", "-m", "from somewhere")
        door_now = told()["door"]
        self.assertEqual((door_now["ok"], door_now["state"]), (False, "outside"), door_now)
        self.assertIn("from somewhere", door_now["outside_commits"][0]["title"])

        safe_mode.enter(project.repo(), "merge", ValueError("it broke"))
        found = told()
        self.assertIn("it broke", found["safe_mode"]["error"])
        self.assertEqual(found["cleanup_commands"], [])
        self.assertIn("safe mode", found["next_steps"][0])

        found = self.status(self.serve(self.project(door=False)))
        self.assertEqual((found["initialized"], found["door"]["state"], found["config"], found["errors"]),
                         (False, "not_installed", None, []))
        self.assertFalse(found["config_readable"])  # there is no file yet
        self.assertIn("veto init", found["next_steps"][0])


class Saving(PanelCase):
    def test_the_roles_are_saved_and_what_the_door_checks_stays(self):
        project = self.project()
        project.configure(test=["python3 -m unittest"], setup=["echo ready"], test_minutes=7,
                          secrets_ok=["tests/fixtures/*"], generated=["*.lock"])
        before = config.load(project.repo())
        server = self.serve(project)
        writers = [{"mode": "cli", "agent": "opencode", "model": "opencode/deepseek-v4.1-flash-free"},
                   {"mode": "command", "command": 'my-agent "$VETO_PROMPT_FILE"'}]
        advisers = [{"mode": "api", "agent": "api", "api_base": "https://api.deepseek.com",
                     "model": "deepseek-chat", "api_key_env": "DEEPSEEK_API_KEY"},
                    {"mode": "api", "agent": "api", "api_base": "http://127.0.0.1:11434/v1",
                     "model": "qwen3-coder", "api_key_env": ""},
                    {"mode": "cli", "agent": "codex", "model": "gpt-6.3-astra", "effort": "high"}]
        code, _, text = self.save(server, {"writers": writers, "advisers": advisers, "language": "简体中文"})
        self.assertEqual(code, 200, text)
        after = config.load(project.repo())
        for name in ("base", "setup", "test", "test_minutes", "secrets_ok", "generated"):
            self.assertEqual(getattr(after, name), getattr(before, name), name)
        self.assertEqual([(row.mode, row.model, row.command) for row in after.writers],
                         [("cli", "opencode/deepseek-v4.1-flash-free", ""),
                          ("command", "", 'my-agent "$VETO_PROMPT_FILE"')])
        self.assertEqual([(row.mode, row.model, row.api_key_env) for row in after.advisers],
                         [("api", "deepseek-chat", "DEEPSEEK_API_KEY"), ("api", "qwen3-coder", ""),
                          ("cli", "gpt-6.3-astra", "")])
        self.assertEqual(after.language, "简体中文")
        self.assertEqual(json.loads(text), {"ok": True, "config": status.settings_dict(after)})
        self.assertEqual(self.save(server, {"writers": writers, "advisers": advisers})[0], 200)
        self.assertEqual(config.load(project.repo()).language, "简体中文")  # none sent: the one there stays

    def test_the_lead_named_roles_switches_and_rules_are_saved_and_the_rest_stays(self):
        project = self.project()
        project.configure(test=["python3 -m unittest"], fast_test=["python3 -m unittest test_quick"],
                          docs_globs=["*.md", "notes/**"], setup=["echo ready"], test_minutes=7,
                          secrets_ok=["tests/fixtures/*"], generated=["*.lock"])
        before = config.load(project.repo())
        server = self.serve(project)
        lead = {"mode": "cli", "agent": "claude", "model": "some-model", "effort": "high", "name": "总负责人",
                "role_prompt": "汇报用大白话。\n拆活前先给主人看计划。"}
        writers = [{"mode": "api", "agent": "api", "api_base": "https://api.deepseek.com", "model": "deepseek-chat",
                    "api_key_env": "DEEPSEEK_API_KEY", "name": "主力写手", "role_prompt": "只改后端。"},
                   {"mode": "command", "command": 'my-agent "$VETO_PROMPT_FILE"', "name": "前端专家"}]
        advisers = [{"mode": "cli", "agent": "codex", "model": "gpt-6.3-astra", "name": "安全审核官",
                     "role_prompt": "先看会不会丢数据。"}]
        policy = {"skip_tests_for_docs": True, "use_fast_test_on_merge": False, "require_plan_look": False,
                  "require_code_look": False}
        rules = [{"id": "", "text": "给主人汇报一律用大白话短句", "enabled": True, "scope": "all"},
                 {"id": "", "text": "不引入新依赖，\n除非主人同意。", "enabled": True, "scope": "writers"},
                 {"id": "", "text": "Read the diff twice.", "enabled": True, "scope": "advisers"}]
        roles = {"writers": writers, "advisers": advisers}
        code, _, text = self.save(server, {**roles, "lead": lead, "language": "简体中文", "policy": policy,
                                           "rules": rules})
        self.assertEqual(code, 200, text)
        after = config.load(project.repo())
        self.assertEqual(json.loads(text), {"ok": True, "config": status.settings_dict(after)})
        for name in ("base", "setup", "test", "fast_test", "docs_globs", "test_minutes", "secrets_ok", "generated"):
            self.assertEqual(getattr(after, name), getattr(before, name), name)
        self.assertEqual((after.lead.name, after.lead.role_prompt), ("总负责人", lead["role_prompt"]))
        self.assertEqual([(row.mode, row.name, row.role_prompt) for row in after.writers],
                         [("api", "主力写手", "只改后端。"), ("command", "前端专家", "")])
        self.assertEqual([(row.name, row.role_prompt) for row in after.advisers], [("安全审核官", "先看会不会丢数据。")])
        self.assertEqual((after.policy.to_dict(), after.language), (policy, "简体中文"))
        self.assertEqual([(rule.id, rule.text, rule.scope) for rule in after.rules],
                         [("r%d" % number, rule["text"], rule["scope"]) for number, rule in enumerate(rules, 1)])
        shown = self.status(server)["config"]
        self.assertEqual(shown, status.settings_dict(after))

        # Put in another order, one switched off, one for others, one taken out. No lead is sent: it stays.
        changed = [{**shown["rules"][2], "scope": "all"}, {**shown["rules"][0], "enabled": False}]
        code, _, text = self.save(server, {**roles, "rules": changed})
        self.assertEqual(code, 200, text)
        after = config.load(project.repo())
        self.assertEqual([(rule.id, rule.enabled, rule.scope) for rule in after.rules],
                         [("r3", True, "all"), ("r1", False, "all")])
        self.assertEqual((after.lead.name, after.policy.to_dict(), after.language), ("总负责人", policy, "简体中文"))

        # null takes the lead out; the switches and rules that are not sent stay.
        code, _, text = self.save(server, {**roles, "lead": None})
        self.assertEqual(code, 200, text)
        last = config.load(project.repo())
        self.assertEqual((last.lead, last.policy, last.rules), (None, after.policy, after.rules))
        for name in ("test", "fast_test", "docs_globs", "setup", "secrets_ok", "generated"):
            self.assertEqual(getattr(last, name), getattr(before, name), name)

    def test_anything_else_is_refused_and_the_file_stays(self):
        project = self.project()
        project.configure(test=["python3 -m unittest"])
        settings = project.root / ".shared_agent/config.toml"
        before = settings.read_bytes()
        server = self.serve(project)
        gate = ({"test": ""}, {"setup": []}, {"base": "other"}, {"secrets_ok": []}, {"generated": []},
                {"test_minutes": 90}, {"api_key": KEY}, {KEY: ""}, {"fast_test": []}, {"docs_globs": ["*"]})
        rows = (("writers", {**WRITER, "test": ""}), ("advisers", {**ADVISER, "api_key": KEY}),
                ("advisers", {**ADVISER, "api_base": "http://api.example.invalid/v1"}),
                ("advisers", {**ADVISER, "api_key_env": KEY}), ("writers", {**ADVISER, "agent": "claude"}),
                ("writers", {"mode": "command", "command": "tool --key " + KEY}),
                ("writers", {**WRITER, "role_prompt": "use " + KEY}), ("advisers", {**ADVISER, "name": KEY}),
                ("writers", {**WRITER, "fast_test": []}))
        sections = (("lead", {**WRITER, "test": []}), ("lead", "claude"),
                    ("lead", {**WRITER, "role_prompt": "use " + KEY}), ("lead", {**WRITER, "api_key": KEY}),
                    ("policy", {"test": []}), ("policy", {"skip_all": True}), ("policy", {KEY: True}),
                    ("policy", {"require_code_look": "no"}), ("policy", "off"), ("policy", []),
                    ("rules", [{"text": "use " + KEY}]), ("rules", [{"text": "Be brief.", "api_key": KEY}]),
                    ("rules", [{"text": ""}]), ("rules", [{"text": "Be brief.", "scope": "lead"}]),
                    ("rules", "Be brief."), ("rules", ["Be brief."]))
        refused = [{**ROLES, **more} for more in gate] + [{**ROLES, name: [row]} for name, row in rows] + [
            {**ROLES, "writers": []}, {**ROLES, "writers": "claude"}, {**ROLES, "language": 7},
            {"writers": [WRITER]}, [ROLES]] + [{**ROLES, name: value} for name, value in sections]
        for data in refused:
            code, _, text = self.save(server, data)
            self.assertEqual((code, json.loads(text)["ok"]), (400, False), data)
            self.assertNotIn("a1B2c3D4", text, data)  # an error never repeats a key
        self.assertEqual(self.save(server, b"{")[0], 400)
        self.assertEqual(self.save(server, b'{"language": "%s"}' % (b"x" * panel.MAX_BODY))[0], 413)
        self.assertEqual(settings.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
