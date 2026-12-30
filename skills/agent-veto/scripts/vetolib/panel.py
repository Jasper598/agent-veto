"""veto panel (handbook 7, items 22, 25 and 27): a page on this computer that shows how the project stands
and lets the owner choose the AIs, each with a name and a role, and set the project's rules.

It listens on 127.0.0.1 only. Each start makes a new key: the link that is printed carries it, and the
page takes it out of the address bar and sends it back in the X-Veto-Token header. Every request has to
name this server in its Host header, and a change in its Origin header too, so that no other website can
reach it through the owner's browser (not by DNS rebinding either). No request is logged, because the
link holds the key.

The page reads status.snapshot() and agents.discover_catalog(), and all it can change is [lead],
[[writers]], [[advisers]], language, [policy] and [[rules]] (config.save_panel_settings()). What the door
checks, the test commands above all, stays as the file has it, and whatever needs the owner's yes stays
with veto's commands.
"""

import hmac
import json
import secrets
import socket
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from vetolib import config, leaks, osutil, status
from vetolib.repo import Attention, Repo

MAX_BODY = 256 * 1024  # bytes of a request that saves the settings
DRAINED = 4 * MAX_BODY  # bytes of a refused request that are still read, so that the answer gets through
SECTIONS = ("lead", "writers", "advisers", "language", "policy", "rules")  # what the page may change
ROW = tuple(config.Agent("", "").to_dict())  # "mode" and the settings of one role
SWITCHES = tuple(config.Policy().to_dict())  # the settings of [policy]
RULE = tuple(config.Rule("", "").to_dict())  # the settings of one [[rules]] table
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; "
       "img-src 'self' data:")
REFUSED = ("veto panel: open the link that veto panel printed. It holds the key of this start.\n"
           "请用 veto panel 打印出来的链接打开。\n")


def cmd_panel(repo, *, port: int = 0, open_browser: bool = True) -> int:
    """Serve the panel of `repo` on 127.0.0.1:`port` (0: any free port) until Ctrl+C and, if
    `open_browser`, open it. Returns the exit code.

    Raises:
        Attention: the port cannot be listened on.
    """
    try:
        server = Panel(repo, port)
    except OSError as error:
        raise Attention("veto panel cannot listen on 127.0.0.1:%d: %s. Without --port it takes a free one."
                        % (port, error)) from None
    with server:
        try:
            print("veto panel: %s" % server.url)
            print("Press Ctrl+C to stop veto panel.", flush=True)
            if open_browser:  # apart, because a browser inside the terminal returns only when it is closed
                threading.Thread(target=_open, args=(server.url,), daemon=True).start()
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nveto panel stopped.", flush=True)
    return 0


def _open(url):
    try:
        webbrowser.open(url)
    except Exception:  # a computer without a browser: the link is printed
        pass


class Panel(ThreadingHTTPServer):
    """The server of one repository. `url` is the link to its page, with the key."""

    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server take a port that is in use.
    allow_reuse_address = not osutil.WINDOWS

    def server_bind(self):
        if osutil.WINDOWS:  # nor may another program take it from this one
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, repo, port=0):
        self.repo = repo
        self.token = secrets.token_urlsafe(24)
        self.saving = threading.Lock()  # one change of config.toml at a time
        super().__init__(("127.0.0.1", port), _Request)
        self.port = self.server_address[1]
        self.hosts = ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port)
        self.origins = tuple("http://" + host for host in self.hosts)
        self.url = "http://127.0.0.1:%d/?token=%s" % (self.port, self.token)

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, (ConnectionError, TimeoutError)):  # a browser that goes away is no fault
            sys.stderr.write("veto panel: a request failed: %s\n" % type(error).__name__)


class _Request(BaseHTTPRequestHandler):
    server_version = "veto-panel"
    sys_version = ""
    timeout = 30  # a client that stops half way does not hold a thread for good

    def log_message(self, format, *args):
        pass  # a request line can hold the key, so no request is written anywhere

    def parse_request(self):
        if not super().parse_request():
            return False
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0] not in self.server.hosts:
            self._refuse()  # another name for this computer: a website may have pointed its own name here
            return False
        return True

    def do_GET(self):
        address = urlsplit(self.path)
        if address.path in ("/", "/index.html"):
            if self._is_key(parse_qs(address.query).get("token", [""])[0]):
                self._reply(200, PAGE, "text/html; charset=utf-8", {"Content-Security-Policy": CSP})
            else:
                self._reply(403, REFUSED.encode(), "text/plain; charset=utf-8")
        elif not address.path.startswith("/api/"):
            self._reply(404, b"not found\n", "text/plain; charset=utf-8")
        elif not self._is_key(self.headers.get("X-Veto-Token", "")):
            self._refuse()
        elif address.path == "/api/status":
            self._answer(lambda: status.snapshot(self.server.repo))
        elif address.path == "/api/catalog":
            self._answer(self._catalog)
        else:
            self._refuse(404, "not found")

    def do_POST(self):
        if not (self._is_key(self.headers.get("X-Veto-Token", ""))
                and self.headers.get("Origin") in self.server.origins):
            self._refuse()
        elif urlsplit(self.path).path != "/api/config":
            self._refuse(404, "not found")
        else:
            self._save()

    def _is_key(self, given):
        return hmac.compare_digest(given.encode("utf-8", "replace"), self.server.token.encode())

    def _catalog(self):
        # Imported here, not above: veto.py loads this module before it knows which command is to run.
        from vetolib import agents

        return agents.discover_catalog(Repo(self.server.repo.root))

    def _answer(self, read):
        try:
            found = read()
        except Exception as error:
            self._json(500, {"ok": False, "error": leaks.blanked(str(error)) or type(error).__name__})
            return
        self._json(200, {"ok": True, **found})

    def _save(self):
        length = self._length()
        if length is None:
            self._refuse(400, "the request does not say how long it is")
            return
        if length > MAX_BODY:
            self._refuse(413, "the request is too large")
            return
        try:
            data = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            self._json(400, {"ok": False, "error": "the request is not JSON"})
            return
        try:
            changes = _changes(data)
            with self.server.saving:
                saved = config.save_panel_settings(Repo(self.server.repo.root), **changes)
        except Attention as refused:
            self._json(400, {"ok": False, "error": leaks.blanked(str(refused))})
            return
        except Exception as error:
            self._json(500, {"ok": False, "error": "the settings could not be saved: %s" % type(error).__name__})
            return
        self._json(200, {"ok": True, "config": status.settings_dict(saved)})

    def _length(self):
        text = self.headers.get("Content-Length", "")
        return int(text) if text.isascii() and text.isdigit() else None

    def _refuse(self, code=403, error="forbidden"):
        if self.command == "POST":  # read what is still coming, or closing would throw the answer away
            self.rfile.read(min(self._length() or 0, DRAINED))
        self._json(code, {"ok": False, "error": error})

    def _json(self, code, data):
        self._reply(code, json.dumps(data).encode(), "application/json")

    def _reply(self, code, body, kind, headers=None):
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                            "Referrer-Policy": "same-origin", **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def _changes(data):
    """The arguments of config.save_panel_settings() for what the page sent. Raises Attention for anything else:
    the page changes the roles, the switches and the rules only, never what the door checks."""
    if not isinstance(data, dict):
        raise Attention("the request has to hold writers and advisers, and may hold the rest of %s"
                        % ", ".join(SECTIONS))
    for name in data:
        if name not in SECTIONS:
            raise Attention("%s cannot be changed here: only %s can" % (_named(name), ", ".join(SECTIONS)))
    changes = {}
    for name in ("writers", "advisers"):
        entries = data.get(name)
        if not isinstance(entries, list) or not entries:
            raise Attention("%s must be a list of one or more rows" % name)
        changes[name] = [_table(entry, "%s[%d]" % (name, number), ROW) for number, entry in enumerate(entries, 1)]
    language = data.get("language")
    if language is not None and not isinstance(language, str):
        raise Attention("language must be the name of a language")
    changes["language"] = (language or "").strip() or None
    if "lead" in data:  # without it the file keeps its [lead]; null takes it out
        changes["lead"] = None if data["lead"] is None else _table(data["lead"], "lead", ROW)
    if data.get("policy") is not None:
        changes["policy"] = _table(data["policy"], "policy", SWITCHES)
    if data.get("rules") is not None:
        if not isinstance(data["rules"], list):
            raise Attention("rules must be a list of rules")
        changes["rules"] = [_table(rule, "rules[%d]" % number, RULE) for number, rule in enumerate(data["rules"], 1)]
    return changes


def _table(entry, where, names):
    """One table as it goes to config, which checks what it holds: only `names` may be set in it."""
    if not isinstance(entry, dict):
        raise Attention("%s must be an object" % where)
    for name in entry:
        if name not in names:
            raise Attention("%s.%s cannot be set: it holds only %s" % (where, _named(name), ", ".join(names)))
    return {name: value.strip() if isinstance(value, str) else value for name, value in entry.items()}


def _named(name):
    """A name that was sent, for an error message."""
    return leaks.blanked(name)[:40]


# The page. It holds no data of the project: all of that comes from /api, and the script only ever puts it
# on the page as text.
PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,">
<title>veto panel</title>
<style>
:root { color-scheme: light dark; --page: #f9f9f9; --surface: #ffffff; --ink: #191919; --muted: #666666;
  --line: rgba(11, 11, 11, 0.14); --code: #f0f0f0; --accent: #1b64be; --good: #0aac23; --warning: #fbb315;
  --critical: #dc3c3d; }
@media (prefers-color-scheme: dark) {
  :root { --page: #0b0b0b; --surface: #191919; --ink: #efefef; --muted: #9c9c9c;
    --line: rgba(255, 255, 255, 0.14); --code: #262626; --accent: #338ced; }
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
body { margin: 0; background: var(--page); color: var(--ink);
  font: 14px/1.5 system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
header { display: flex; flex-wrap: wrap; gap: 4px 16px; align-items: center; padding: 10px 16px;
  background: var(--surface); border-bottom: 1px solid var(--line); }
h1 { font-size: 18px; margin: 0; }
h2 { font-size: 13px; letter-spacing: 0.04em; color: var(--muted); margin: 0 0 8px; }
h3 { font-size: 14px; margin: 12px 0 4px; }
p { margin: 6px 0; overflow-wrap: anywhere; }
ul, ol { margin: 6px 0; padding-left: 20px; overflow-wrap: anywhere; }
.path, .muted { color: var(--muted); }
.path { font-size: 12px; overflow-wrap: anywhere; }
.right { margin-left: auto; display: flex; gap: 12px; align-items: center; color: var(--muted); font-size: 12px; }
main { max-width: 1200px; margin: 0 auto; padding: 16px; display: grid; grid-template-columns: minmax(0, 1fr);
  gap: 12px; }
#banners:empty { display: none; }
#banners { display: grid; gap: 8px; }
.banner { background: var(--surface); border: 1px solid var(--line); border-left: 6px solid var(--accent);
  border-radius: 8px; padding: 8px 14px; }
.banner p { white-space: pre-wrap; }
.banner.critical { border-left-color: var(--critical);
  background: color-mix(in srgb, var(--critical) 10%, var(--surface)); }
.banner.warning { border-left-color: var(--warning);
  background: color-mix(in srgb, var(--warning) 12%, var(--surface)); }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr)); gap: 12px;
  align-items: start; }
.card { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px;
  min-width: 0; }
.card.wide { grid-column: 1 / -1; }
.label { color: var(--muted); font-size: 12px; font-weight: 600; }
code, pre { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 12px;
  background: var(--code); border-radius: 4px; }
code { padding: 0 4px; overflow-wrap: anywhere; }
pre { padding: 8px; max-height: 320px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 10px; margin: 6px 0; }
dt { color: var(--muted); }
dd { margin: 0; }
summary { cursor: pointer; margin: 4px 0; }
.steps li { white-space: pre-wrap; margin-bottom: 6px; }
.command { display: flex; gap: 8px; align-items: flex-start; margin: 4px 0; }
.command code { flex: 1; min-width: 0; }
.chip { display: inline-flex; gap: 5px; align-items: center; border: 1px solid var(--line); border-radius: 999px;
  padding: 0 9px; font-weight: 600; font-size: 12px; }
.chip .icon { font-weight: 800; }
.chip.good { border-color: var(--good); }
.chip.good .icon { color: var(--good); }
.chip.warning { border-color: var(--warning); }
.chip.warning .icon { color: var(--warning); }
.chip.critical { border-color: var(--critical); }
.chip.critical .icon { color: var(--critical); }
.chip.info .icon { color: var(--accent); }
button, input, select, textarea { font: inherit; color: var(--ink); background: var(--surface);
  border: 1px solid var(--line); border-radius: 6px; padding: 4px 9px; }
button { cursor: pointer; }
button:hover:not(:disabled) { border-color: var(--accent); }
button:disabled { opacity: 0.45; cursor: default; }
button.primary, .modes button.on { background: var(--accent); border-color: var(--accent); color: #ffffff;
  font-weight: 600; }
input, select, textarea { width: 100%; min-width: 0; }
input[type="checkbox"] { width: auto; margin: 4px 0 0; }
textarea { min-height: 54px; resize: vertical; font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
textarea.prose { font-family: inherit; font-size: 13px; }
.row { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; margin: 8px 0; }
.rowhead { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.rank { font-weight: 700; min-width: 1.4em; }
.modes { display: flex; flex-wrap: wrap; gap: 4px; }
.order { margin-left: auto; display: flex; gap: 4px; }
.fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr)); gap: 8px;
  margin-top: 8px; align-items: start; }
.field { min-width: 0; }
.field span { display: block; color: var(--muted); font-size: 12px; }
.field input + input, .field label + input { margin-top: 4px; }
.fields .wide { grid-column: 1 / -1; margin: 0; }
.field .chip { display: inline-flex; margin-top: 4px; color: inherit; }
.field .chip span { display: inline; color: inherit; }
#roles > .field { display: block; max-width: 340px; margin: 12px 0 0; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
.group { border-top: 1px solid var(--line); margin-top: 16px; padding-top: 4px; }
.hint { border-left: 3px solid var(--warning); padding-left: 8px; }
.switch { display: flex; gap: 8px; align-items: flex-start; margin: 8px 0; }
.switch > span { min-width: 0; overflow-wrap: anywhere; }
.rule { display: grid; grid-template-columns: auto minmax(0, 1fr) minmax(110px, auto) auto; gap: 8px;
  align-items: start; margin: 8px 0; }
.rule textarea { min-height: 32px; }
.rule.off textarea { color: var(--muted); }
@media (max-width: 600px) {
  .rule { grid-template-columns: auto minmax(0, 1fr); }
  .rule > select, .rule > .order { grid-column: 2; }
}
#new-rule { flex: 1 1 240px; width: auto; }
.pills { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.pills button { border-radius: 999px; font-size: 12px; }
#savebar { position: sticky; bottom: 0; z-index: 1; box-shadow: 0 -4px 12px rgba(0, 0, 0, 0.08); }
#savebar .actions { margin-top: 0; }
#savebar p { margin-bottom: 0; font-size: 12px; }
</style>
</head>
<body>
<header>
  <h1>veto panel</h1>
  <span class="path" id="path"></span>
  <span class="right"><span id="checked"></span><button type="button" id="lang"></button></span>
</header>
<main>
  <div id="banners" aria-live="polite"></div>
  <div id="live" class="grid"></div>
  <section class="card" id="roles">
    <h2 data-i18n="roles"></h2>
    <p class="muted" data-i18n="roles_note"></p>
    <p class="muted" id="no-config" hidden></p>
    <p class="muted" id="catalog-note"></p>
    <div class="group">
      <h3 data-i18n="lead_title"></h3>
      <p class="muted" data-i18n="lead_note"></p>
      <div id="lead"></div>
    </div>
    <div class="group" id="writers"></div>
    <div class="group" id="advisers"></div>
    <label class="field"><span data-i18n="language"></span><input id="language" spellcheck="false" autocomplete="off"></label>
  </section>
  <section class="card" id="wall">
    <h2 data-i18n="wall"></h2>
    <div id="truth"></div>
    <div class="group">
      <h3 data-i18n="policy_title"></h3>
      <div id="policy"></div>
    </div>
    <div class="group">
      <h3 data-i18n="rules_title"></h3>
      <p class="muted" data-i18n="rules_note"></p>
      <div id="rules"></div>
      <div id="rule-add" hidden>
        <div class="actions">
          <input id="new-rule" maxlength="500" autocomplete="off">
          <button type="button" id="add-rule" data-i18n="add_rule"></button>
        </div>
        <div id="examples" class="pills"></div>
      </div>
    </div>
  </section>
  <section class="card" id="savebar">
    <div class="actions">
      <button type="button" class="primary" id="save" data-i18n="save"></button>
      <button type="button" id="reload" data-i18n="reload"></button>
      <button type="button" id="refresh" data-i18n="refresh"></button>
      <span id="save-status" role="status"></span>
    </div>
    <p class="muted" data-i18n="comments_note"></p>
  </section>
</main>
<script>
"use strict";
(() => {
const token = new URLSearchParams(window.location.search).get("token") || "";
history.replaceState(null, "", "/");

const TEXT = {
  en: {
    checked: "checked {0}",
    gone: "veto panel cannot be reached: it may have been stopped (Ctrl+C). Nothing here is updating.",
    forbidden: "The key was refused: open the link that veto panel printed.",
    server: "veto panel could not answer: {0}",
    not_installed_title: "veto is not installed in this project",
    not_installed: "Run veto init to see what it would change, then veto init --yes.",
    safe_title: "Safe mode: the main branch is locked",
    safe_body: "veto met something it did not foresee ({0}): {1}",
    safe_unknown: "veto is in safe mode, and why cannot be read.",
    safe_log: "Details: {0}",
    safe_how: "Only the owner can end it: veto init --yes --said \"<the owner's exact words>\" (or --item <n>).",
    door_title: "The door is not locked",
    door_how: "Do what is said here, then run veto status.",
    config_title: "The settings cannot be used",
    config_how: "This page recovers once .shared_agent/config.toml is fixed.",
    busy: "A veto command (merge, allow or release) is running: tests may be in progress and this may change.",
    errors_title: "Some parts could not be read",
    door: "Door",
    door_locked: "locked",
    door_unrecorded: "locked (a move is still to be written down)",
    door_not_installed: "not installed",
    door_missing: "hook missing",
    door_foreign: "another hook is in its place",
    door_changed: "hook changed",
    door_not_executable: "hook not executable",
    door_no_record: "no record of the main branch",
    door_outside: "main branch changed outside the door",
    door_unknown: "cannot be checked",
    door_note: "veto status also tries the door with Git.",
    outside_commits: "Commits from outside the door",
    main_branch: "Main branch",
    last_in: "Last in",
    nothing_in: "nothing since veto was installed",
    own_change: "the owner's own change",
    claimed: "commits from outside that the owner claimed",
    trusted: "commits the trusted remote already had",
    tested: "tested",
    tested_fast: "fast-tested (full suite runs at release)",
    tested_docs: "docs-only (tests skipped by policy; full suite runs at release)",
    untested: "untested",
    version: "Version and plan",
    since: "since {0}",
    none_open: "no version is open",
    new_plan: "New plan:",
    preview_ready: "The release list is ready for the owner",
    gate: "Gate settings (read only)",
    no_test: "no test command: every change is recorded as untested",
    queue: "Waiting queue",
    queue_empty: "Nothing is waiting.",
    handed_in: "handed in {0}",
    deleted: "its branch is deleted: the next veto merge takes it off the queue",
    withdrawn: "its commit is gone: the next veto merge takes it off the queue",
    sent_back: "Sent back, not fixed",
    nothing_back: "Nothing.",
    why_missing: "no such branch",
    why_uncommitted: "uncommitted files",
    why_secret: "looks like a secret",
    why_conflict: "conflict with the main branch",
    why_tests: "tests failed",
    why_collision: "file names differ only in case",
    changed_since: "The branch changed since (now {0}) and was not handed in again.",
    log_file: "Test output: {0}",
    no_log: "No test output.",
    looks: "Looks (advice)",
    no_looks: "None yet.",
    look_plan: "Advice on the plan of {0}",
    look_code: "Advice on the code of {0}",
    all_of_it: "all of it",
    answered: "answered",
    not_answered: "not answered yet",
    cleanup: "Workspaces to remove",
    no_cleanup: "Nothing to clean up.",
    cleanup_hidden: "Not shown in safe mode.",
    cleanup_hint: "Pass the answers on first, then run:",
    copy: "Copy",
    copied: "Copied",
    next: "What to do next",
    next_note: "",
    roles: "AI roles",
    roles_note: "Saved here: the lead, writers, advisers, language, the workflow switches and the project's rules. The test commands and the other settings of the door stay as they are. Starting, letting in and releasing are still decided in chat.",
    no_config: "The saved settings cannot be read now (see above). Writers and advisers can be filled in and saved; the lead and the rules wall wait until the settings can be read.",
    config_back: "The saved settings can be read now. “Reload saved config” shows them and drops the unsaved changes.",
    unreadable: "config.toml is missing or has a syntax error: saving is off until it is fixed.",
    stale: "config.toml has changed since this page read it: ↺ shows it; saving would overwrite it.",
    needs_config: "This can be changed once the settings can be read.",
    loading: "Loading…",
    lead_title: "Lead coordinator ([lead])",
    lead_note: "The lead only plans, hands out work and checks it, and writes no business code. In an Orca chat the model in use is whatever the chat window runs; a lead that starts reads this positioning and the project's rules below with veto status.",
    lead_on: "Set up a lead and its positioning",
    writers_title: "Writers ([[writers]])",
    writers_note: "The lead uses #1 unless another one fits the task better.",
    advisers_title: "Advisers ([[advisers]])",
    advisers_note: "Asked in order: the next one only when the one before cannot.",
    add_writers: "+ Add writer role",
    add_advisers: "+ Add adviser role",
    no_rows: "None yet.",
    mode_cli: "Local tool (CLI)",
    mode_api: "Compatible API",
    mode_api_writers: "Compatible API (veto write)",
    mode_command: "Custom command",
    name: "Role name",
    name_lead: "e.g. Lead coordinator",
    name_writers: "e.g. Main writer / Frontend expert",
    name_advisers: "e.g. Security reviewer / UX adviser",
    role_prompt: "Positioning (role_prompt)",
    prompt_lead: "How to lead and report: the lead reads it with veto status",
    prompt_writers: "Strengths, code style and limits: sent along with every task",
    prompt_advisers: "What to look for: sent along with every look",
    agent: "Tool",
    model: "Model",
    effort: "Effort",
    preset: "API provider preset",
    command: "Command",
    model_optional: "Model (optional)",
    effort_optional: "Effort (optional)",
    api_base: "API address (api_base)",
    api_key_env: "Key variable api_key_env (optional)",
    api_key_example: "e.g. DEEPSEEK_API_KEY",
    key_cleared: "The address is on another server now, so the key variable {0} was taken out: the old key is not sent to a new address.",
    env_present: "environment variable set",
    env_missing: "set the environment variable before use",
    no_key: "no key needed",
    api_note: "The settings hold only the name of the variable, never the key.",
    api_note_writers: "The settings hold only the name of the variable, never the key. veto write sends the task, the list of files and the files given with --file; the model cannot open other files.",
    api_note_advisers: "The settings hold only the name of the variable, never the key. An API adviser gets the plan and this version's diff only; to let DeepSeek or GLM open the older files of the whole repository, connect them through the local tool OpenCode.",
    choose_tool: "Choose a tool…",
    choose_model: "Choose a model…",
    only_orca: "This tool can only give advice inside Orca.",
    move_up: "Move up",
    move_down: "Move down",
    delete: "Delete",
    language: "Language of the advice (language)",
    wall: "Project rules",
    gate_title: "Main branch door",
    gate_locked: "locked now",
    gate_open: "NOT locked",
    gate_safe: "safe mode: nothing gets in",
    gate_checking: "checking…",
    floor_title: "Always",
    floor_text: "veto merge sends back a change with a password or key that it detects; only the owner's own veto allow lets one in, with a warning. veto start, veto allow and veto release always need the owner's yes.",
    tests_title: "Test commands (read only)",
    tests_fast: "Fast (fast_test)",
    tests_full: "Full (test)",
    tests_note: "The test commands cannot be changed on this page, so that no stray click turns testing off.",
    tests_unknown: "They cannot be read now.",
    policy_title: "Workflow switches ([policy])",
    policy_skip_tests_for_docs: "Changes of documentation only get in without a run of the code tests (veto release still runs the full tests). Keep this off if merging into the main branch publishes the project right away.",
    policy_use_fast_test_on_merge: "Everyday merges run the fast test (fast_test) when there is one (veto release runs the full test).",
    policy_require_plan_look: "An independent adviser must look at the plan before work starts.",
    policy_require_code_look: "An independent adviser must look at the code before a release.",
    rules_title: "Rules of this project ([[rules]])",
    rules_note: "Told to the writers or advisers that each rule is for; the lead reads them with veto status.",
    no_rules: "No rules yet.",
    rule_on: "On",
    rule_text: "Rule",
    scope: "Applies to",
    scope_all: "Everyone",
    scope_writers: "Writers only",
    scope_advisers: "Advisers only",
    rule_new: "A new rule…",
    add_rule: "+ Add rule",
    example_plain: "Report to the owner in short, plain sentences",
    example_deps: "Add no third-party dependency without approval",
    example_reading: "Read the existing code before changing it",
    save: "Save Roles & Rules",
    reload: "↺ Reload saved config",
    refresh: "↻ Refresh tools",
    saving: "Saving…",
    saved: "Saved. It applies from the next task.",
    save_failed: "Not saved: {0}",
    reload_failed: "Not reloaded: {0}",
    reloaded: "Reloaded from config.toml.",
    unsaved: "Unsaved changes",
    comments_note: "Saving rewrites config.toml: comments written by hand are not kept.",
    detecting: "Looking for tools…",
    catalog_failed: "Looking for tools failed: {0}",
    found: "Found on this computer: {0}.",
    nothing_installed: "No tool found yet.",
    refresh_hint: "Something missing? The first question to Orca can time out: try Refresh.",
  },
  zh: {
    checked: "刷新于 {0}",
    gone: "连不上 veto panel：它可能已经关闭（Ctrl+C）。页面不再更新。",
    forbidden: "口令不对：请用 veto panel 打印出来的链接重新打开。",
    server: "veto panel 出错：{0}",
    not_installed_title: "这个项目还没装 veto",
    not_installed: "运行 veto init 看它会改什么，确认后运行 veto init --yes。",
    safe_title: "安全模式：主分支已锁",
    safe_body: "veto 碰到了没料到的情况（{0}）：{1}",
    safe_unknown: "veto 处于安全模式，原因读不出来。",
    safe_log: "详细记录：{0}",
    safe_how: "只有主人能解除：主人点头后运行 veto init --yes --said \"<主人的原话>\"（或 --item <n>）。",
    door_title: "门没锁好",
    door_how: "按这里说的处理，然后运行 veto status。",
    config_title: "设置读不了",
    config_how: "修好 .shared_agent/config.toml 后页面自动恢复。",
    busy: "veto 正在合入或跑测试（merge / allow / release），状态可能马上变化。",
    errors_title: "有些部分读不出来",
    door: "门锁",
    door_locked: "已锁好",
    door_unrecorded: "已锁好（有一次移动待记账）",
    door_not_installed: "未安装",
    door_missing: "缺少钩子",
    door_foreign: "钩子被别的脚本占了",
    door_changed: "钩子被改过",
    door_not_executable: "钩子不可执行",
    door_no_record: "没有主分支记录",
    door_outside: "主分支在门外被改过",
    door_unknown: "无法检查",
    door_note: "veto status 还会用 Git 实际试一次门锁。",
    outside_commits: "门外进来的提交",
    main_branch: "主分支",
    last_in: "最近进门",
    nothing_in: "安装以来还没有东西进门",
    own_change: "主人自己的改动",
    claimed: "主人认领的门外提交",
    trusted: "可信远端已有的提交",
    tested: "测过",
    tested_fast: "只跑过快测（发版时补跑总测）",
    tested_docs: "只改文档、按规矩免测（发版时补跑总测）",
    untested: "没测过",
    version: "版本与计划",
    since: "{0} 开始",
    none_open: "没有开着的版本",
    new_plan: "新计划：",
    preview_ready: "发布清单已备好，等主人过目",
    gate: "门的设置（只读）",
    no_test: "没有测试命令：每次进门都记作“没测过”",
    queue: "排队中",
    queue_empty: "没有在排队的。",
    handed_in: "{0} 交来",
    deleted: "分支已删除：下次 veto merge 会把它撤出队列",
    withdrawn: "提交已不在仓库：下次 veto merge 会把它撤出队列",
    sent_back: "退回未修好",
    nothing_back: "没有。",
    why_missing: "分支不存在",
    why_uncommitted: "有没提交的文件",
    why_secret: "疑似带密码",
    why_conflict: "和主分支冲突",
    why_tests: "测试没过",
    why_collision: "文件名只差大小写",
    changed_since: "之后分支又有新提交（现在 {0}），还没重新交。",
    log_file: "测试输出：{0}",
    no_log: "没有测试输出。",
    looks: "请人看（意见）",
    no_looks: "还没有。",
    look_plan: "{0} 的计划意见",
    look_code: "{0} 的代码意见",
    all_of_it: "全部",
    answered: "已答",
    not_answered: "还没答",
    cleanup: "可以收掉的工作区",
    no_cleanup: "没有要收的。",
    cleanup_hidden: "安全模式下不显示。",
    cleanup_hint: "先把意见转给主人，再运行：",
    copy: "复制",
    copied: "已复制",
    next: "下一步",
    next_note: "veto 给负责人 AI 的下一步（英文原文）：",
    roles: "AI 角色",
    roles_note: "这里保存总负责人、写手、顾问、意见语言、流程开关和项目规矩；测试命令等门的设置原样保留。开工、放行、打标签仍在聊天里拍板。",
    no_config: "现在读不到已存的设置（见上方提示）。可以先填好写手和顾问再保存；总负责人和规矩墙要等设置能读了才能改。",
    config_back: "现在能读到已存的设置了。点“重新载入已存配置”可以看到，未保存的改动会丢掉。",
    unreadable: "config.toml 缺失或有语法错误：保存已停用，修好文件后自动恢复。",
    stale: "页面读取之后 config.toml 被改过了：点 ↺ 看最新内容；直接保存会覆盖那些改动。",
    needs_config: "设置能读了才能在这里改。",
    loading: "正在读取…",
    lead_title: "总负责人（项目管家 / Lead Coordinator · [lead]）",
    lead_note: "总负责人只管拆计划、派活与把关，不亲自写业务代码；在 Orca 聊天里当前对话模型由聊天窗口决定，负责人启动跑 veto status 时会自动读取这里的定位嘱咐和下方的项目规矩。",
    lead_on: "设置总负责人与定位",
    writers_title: "写代码团队（Writers · [[writers]]）",
    writers_note: "负责人默认用 #1，别人更对口时可以换人。",
    advisers_title: "独立顾问团队（Advisers · [[advisers]]）",
    advisers_note: "按顺序请：前一个不行才换下一个。",
    add_writers: "+ 新增写代码角色",
    add_advisers: "+ 新增顾问角色",
    no_rows: "还没有。",
    mode_cli: "本机工具 CLI",
    mode_api: "直连兼容 API",
    mode_api_writers: "直连兼容 API（veto write）",
    mode_command: "自定义命令 Command",
    name: "角色名称",
    name_lead: "例如 总负责人",
    name_writers: "主力写手 / 前端专家",
    name_advisers: "安全审核官 / 用户体验顾问",
    role_prompt: "角色专属定位",
    prompt_lead: "写明怎么带队、怎么汇报，负责人跑 veto status 时看到",
    prompt_writers: "写明专长、代码风格和边界嘱咐，派活时自动带上",
    prompt_advisers: "写明审阅重点和视角，请人看时自动带上",
    agent: "工具",
    model: "模型",
    effort: "强度",
    preset: "API 服务商预设",
    command: "命令",
    model_optional: "模型（可不填）",
    effort_optional: "强度（可不填）",
    api_base: "接口地址 api_base",
    api_key_env: "密钥变量名 api_key_env（可空）",
    api_key_example: "例如 DEEPSEEK_API_KEY",
    key_cleared: "接口换了域名，已清空密钥变量名 {0}，免得旧密钥发给新地址。",
    env_present: "环境变量已就绪",
    env_missing: "调用前需设环境变量",
    no_key: "无需密钥",
    api_note: "配置文件只存环境变量名，绝不存真实密钥。",
    api_note_writers: "配置文件只存环境变量名，绝不存真实密钥。veto write 会发送任务书、文件清单和 --file 指定的文件，模型翻不了别的文件。",
    api_note_advisers: "配置文件只存环境变量名，绝不存真实密钥。直连 API 顾问只收到计划与本次代码改动对比；想让 DeepSeek / GLM 翻阅全库旧文件，可改选本机工具 OpenCode 接入。",
    choose_tool: "选择工具…",
    choose_model: "选择模型…",
    only_orca: "这个工具提意见只能在 Orca 里。",
    move_up: "上移",
    move_down: "下移",
    delete: "删除",
    language: "意见用什么语言写（language）",
    wall: "项目规矩墙",
    gate_title: "主分支门锁",
    gate_locked: "当前已锁好",
    gate_open: "没有锁好！",
    gate_safe: "安全模式：主分支暂停进门",
    gate_checking: "正在检查…",
    floor_title: "密钥与拍板底线",
    floor_text: "进门（veto merge）会退回检测到带密钥的改动，只有主人用 veto allow 明确放行的例外（会先提醒）；开工（start）、放行（allow）、打标签（release）永远要主人点头。",
    tests_title: "当前测试命令（只读）",
    tests_fast: "快测 fast_test",
    tests_full: "总测 test",
    tests_note: "测试命令在网页上改不了（要改请改 config.toml），免得误点关掉测试。",
    tests_unknown: "现在读不到。",
    policy_title: "流程开关（[policy]）",
    policy_skip_tests_for_docs: "纯文档改动过门免跑代码测试（发版前仍自动跑总测；注：若项目一进主分支就自动上线，请保持关闭）",
    policy_use_fast_test_on_merge: "日常交活优先跑快速测试 fast_test（发版前自动跑完整 test 总测）",
    policy_require_plan_look: "开工前必须请独立顾问审计划",
    policy_require_code_look: "发版前必须请独立顾问审代码",
    rules_title: "自定义项目规矩（[[rules]]）",
    rules_note: "按适用对象带给写手和顾问；负责人在 veto status 里也能看到。",
    no_rules: "还没有规矩。",
    rule_on: "启用",
    rule_text: "规矩内容",
    scope: "适用对象",
    scope_all: "全部角色",
    scope_writers: "仅写代码",
    scope_advisers: "仅顾问",
    rule_new: "写一条新规矩…",
    add_rule: "+ 添加规矩",
    example_plain: "给主人汇报一律用大白话短句",
    example_deps: "禁止引入未经批准的第三方依赖",
    example_reading: "改动前先读懂现有代码",
    save: "保存全部角色与规矩",
    reload: "↺ 重新载入已存配置",
    refresh: "↻ 重新探测本机工具",
    saving: "正在保存…",
    saved: "已保存。下次派活和请人看时生效。",
    save_failed: "没有保存：{0}",
    reload_failed: "没有重新载入：{0}",
    reloaded: "已从 config.toml 重新载入。",
    unsaved: "有未保存的改动",
    comments_note: "保存会重写 config.toml，手写的注释不保留。",
    detecting: "正在探测本机工具…",
    catalog_failed: "探测失败：{0}",
    found: "本机探测到：{0}。",
    nothing_installed: "还没探测到工具。",
    refresh_hint: "少了什么？第一次问 Orca 可能超时，点“重新探测”再试。",
  },
};

const POLL_MS = 4000;
const ICONS = {good: "✓", warning: "!", critical: "✕", info: "•", idle: "–"};
// What the lists offer besides what was found, worded in both languages.
const CUSTOM = "__custom__";  // a value of one's own, typed into the box under the list
const CUSTOM_TOOL = "✏️ 手填其他工具 / Custom...";
const CUSTOM_MODEL = "✏️ 手填其他模型 / Custom model...";
const CUSTOM_EFFORT = "✏️ 手填 / Custom...";
const DEFAULT_EFFORT = "默认 / Default";
const OWN_ADDRESS = "自定义兼容接口 / Custom URL";
const EFFORTS = ["low", "medium", "high", "xhigh", "max"];  // where a model names none
const SWITCHES = ["skip_tests_for_docs", "use_fast_test_on_merge", "require_plan_look", "require_code_look"];
const SCOPES = ["all", "writers", "advisers"];
const EXAMPLES = ["example_plain", "example_deps", "example_reading"];
const RUN = {full: "tested", fast: "tested_fast", docs: "tested_docs"};  // the text for a test_tier
// What a row holds in each mode besides its name and role_prompt, and so what it sends.
const FIELDS = {cli: ["agent", "model", "effort"], command: ["command", "agent", "model", "effort"],
  api: ["model", "effort", "api_base", "api_key_env"]};
// What a row keeps for every mode that it has been in, so that switching back finds it again.
const OWN = ["agent", "model", "effort", "command", "api_base", "api_key_env", "customAgent", "customModel",
  "customEffort", "ownAddress", "paired"];

let lang = /^zh/i.test(navigator.language || "") ? "zh" : "en";
let picked = false;  // the language button was used
let snapshot = null;
let trouble = null;  // why the status cannot be had: a text key and its value
let drawn = "";  // what the status part was drawn from
let noted = "";  // what the note by the save button was drawn from
let catalog = null;
let problem = "";  // why the catalog cannot be had
let detecting = false;
let polling = false;
let timer = 0;
let refreshers = [];  // of the rows of the editor, to fill their lists again when the catalog arrives
const unfolded = new Set();  // the branches sent back whose details are open
const editor = {lead: null, leadOn: false, leadApi: false, writers: [], advisers: [], policy: {}, rules: [],
  loaded: false, dirty: false, saving: false, note: null, read: ""};
let generation = 0;  // grows when Save or Reload brings newer settings: a status asked for before that is dropped
// What Save writes, as the file has it: when that changes under the page, the page says so.
const savedParts = (config) =>
  JSON.stringify([config.lead, config.writers, config.advisers, config.language, config.policy, config.rules]);

// --- building the page: nothing is ever read as HTML

const $ = (id) => document.getElementById(id);
const t = (key, ...values) => (TEXT[lang][key] ?? TEXT.en[key] ?? key)
  .replace(/\{(\d)\}/g, (match, number) => String(values[number] ?? ""));

const kept = (children) => children.flat(Infinity)
  .filter((child) => child !== null && child !== undefined && child !== false && child !== "");

function fill(node, ...children) {
  node.replaceChildren(...kept(children));
  return node;
}

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name === "text") node.textContent = value;
    else if (name === "class") node.className = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : String(value));
  }
  node.append(...kept(children));  // not fill(), which would take the text away again
  return node;
}

const code = (text) => el("code", {text});
const muted = (text) => el("p", {class: "muted", text});
const label = (text) => el("span", {class: "label", text});
const chip = (kind, text) => el("span", {class: "chip " + kind},
  el("span", {class: "icon", "aria-hidden": "true", text: ICONS[kind]}), text);
const card = (title, ...children) => el("section", {class: "card"}, el("h2", {text: title}), ...children);
const time = (at) => (at ? new Date(at.slice(0, 19) + "Z").toLocaleString(lang === "zh" ? "zh-CN" : undefined) : "");

async function api(path, options = {}) {
  const response = await fetch(path, {cache: "no-store", ...options,
    headers: {...options.headers, "X-Veto-Token": token}});
  let data = null;
  try { data = await response.json(); } catch (error) { data = null; }
  return {code: response.status, data};
}

// --- the status, asked for every few seconds

async function poll() {
  if (polling) return;
  polling = true;
  clearTimeout(timer);
  const asked = generation;
  try {
    const {code, data} = await api("/api/status");
    if (code === 200 && data) {
      if (asked === generation) snapshot = data;
      trouble = null;
    } else trouble = code === 403 ? ["forbidden"] : ["server", (data && data.error) || code];
  } catch (error) {
    trouble = ["gone"];
  }
  polling = false;
  try { drawStatus(); } finally { timer = setTimeout(poll, POLL_MS); }
}

// Draws what only shows how things stand. The editor is filled from the first settings that can be read, and
// after that no answer of the server touches what is in it.
function drawStatus() {
  const config = snapshot && snapshot.config;
  if (config && !editor.loaded && !editor.dirty) {
    if (!picked && /chinese|中文|汉语|漢語|^zh/i.test(config.language)) setLanguage("zh");
    loadEditor(config);
  }
  // Rows typed before the saved ones could be read stay: the page only says that those can be read now.
  $("no-config").hidden = !(snapshot && !editor.loaded);
  $("no-config").textContent = t(config ? "config_back" : "no_config");
  $("checked").textContent = snapshot ? t("checked", time(snapshot.checked_at)) : "";
  $("path").textContent = snapshot ? snapshot.repository : "";
  drawNote();  // whether saving is possible follows the status
  const seen = JSON.stringify([lang, trouble, snapshot && {...snapshot, checked_at: null}]);
  if (seen === drawn) return;  // nothing new, so what is unfolded or selected stays
  drawn = seen;
  if (!editor.loaded) drawSettings();  // only to say that they are waited for, or cannot be read
  fill($("banners"), banners());
  fill($("truth"), truth());
  const s = snapshot;
  fill($("live"), s ? [doorCard(s), versionCard(s), queueCard(s), backCard(s), looksCard(s), cleanupCard(s),
    nextCard(s)] : null);
}

function banner(kind, title, ...lines) {
  return el("div", {class: "banner " + kind, role: kind === "critical" ? "alert" : null},
    el("strong", {text: title}), lines.filter(Boolean).map((line) => el("p", {text: line})));
}

function banners() {
  const found = [];
  if (trouble) found.push(banner("critical", t(...trouble)));
  const s = snapshot;
  if (!s) return found;
  if (!s.initialized) found.push(banner("warning", t("not_installed_title"), t("not_installed")));
  const safe = s.safe_mode;
  if (safe) {
    const when = [time(safe.at), safe.command && "veto " + safe.command].filter(Boolean).join(", ");
    found.push(banner("critical", t("safe_title"), safe.error ? t("safe_body", when, safe.error) : t("safe_unknown"),
      safe.log && t("safe_log", safe.log), t("safe_how")));
  }
  if (s.initialized && !s.door.ok) found.push(banner("critical", t("door_title"), s.door.detail, t("door_how")));
  if (s.config_error) found.push(banner("warning", t("config_title"), s.config_error, t("config_how")));
  if (s.busy) found.push(banner("info", t("busy")));
  if (s.errors.length) found.push(banner("warning", t("errors_title"), ...s.errors));
  return found;
}

function lastIn(last) {
  if (!last) return t("nothing_in");
  const what = (last.branches || []).join(", ")
    || (!last.outside ? t("own_change") : last.owner !== null ? t("claimed") : t("trusted"));
  return [what, time(last.at), t(RUN[last.test_tier] || "untested")].join(" · ");
}

function doorCard(s) {
  const door = s.door;
  const main = s.main;
  return card(t("door"),
    el("p", null, chip(door.ok ? "good" : "critical", t("door_" + door.state))),
    door.detail ? muted(door.detail) : null,
    door.ok ? muted(t("door_note")) : null,
    door.outside_commits.length ? [el("p", null, label(t("outside_commits"))),
      el("ul", null, door.outside_commits.map((found) => el("li", null, code(found.short), " ", found.title)))] : null,
    main.commit ? el("p", null, label(t("main_branch")), " ", code(main.short), " ", main.subject) : null,
    el("p", null, label(t("last_in")), " ", lastIn(main.last_in)));
}

function versionCard(s) {
  const version = s.version;
  const config = s.config;
  const commands = (list) => list.map((command) => el("div", null, code(command)));
  return card(t("version"),
    el("p", null, version.open
      ? [chip("info", version.open), " ", el("span", {class: "muted", text: t("since", time(version.started_at))})]
      : chip("idle", t("none_open"))),
    version.new_plan ? el("p", null, label(t("new_plan")), " ", version.new_plan) : null,
    version.preview_ready ? el("p", null, chip("warning", t("preview_ready"))) : null,
    config ? [el("p", null, label(t("gate"))), el("dl", null,
      el("dt", {text: "base"}), el("dd", null, code(config.base)),
      config.fast_test.length ? [el("dt", {text: "fast_test"}), el("dd", null, commands(config.fast_test))] : null,
      el("dt", {text: "test"}), el("dd", null,
        config.test.length ? commands(config.test) : chip("warning", t("no_test"))),
      config.setup.length ? [el("dt", {text: "setup"}), el("dd", null, commands(config.setup))] : null)] : null);
}

function queueCard(s) {
  const entry = (item, note) => el("li", null, code(item.branch), " ", code(item.short), " ", item.subject,
    el("div", {class: "muted", text: [t("handed_in", time(item.at)), note].filter(Boolean).join(" · ")}));
  return card(t("queue"), s.waiting.length + s.withdrawn.length
    ? el("ul", null, s.waiting.map((item) => entry(item, item.deleted && t("deleted"))),
      s.withdrawn.map((item) => entry(item, t("withdrawn"))))
    : muted(t("queue_empty")));
}

function backCard(s) {
  return card(t("sent_back"), s.sent_back.length ? s.sent_back.map((back) => {
    const key = back.branch + "@" + back.commit;
    const reason = TEXT.en["why_" + back.why] ? t("why_" + back.why) : back.reason;
    const details = el("details", null,
      el("summary", null, code(back.branch), " ", chip("critical", reason)),
      back.detail.length ? el("ul", null, back.detail.map((line) => el("li", {text: line}))) : null,
      back.changed ? el("p", {text: t("changed_since", back.tip.slice(0, 12))}) : null,
      back.advice ? muted(back.advice) : null,
      back.log ? muted(t("log_file", back.log)) : null,
      back.log_tail.length ? el("pre", {text: back.log_tail.join("\n")}) : muted(t("no_log")));
    details.open = unfolded.has(key);
    details.addEventListener("toggle", () => (details.open ? unfolded.add(key) : unfolded.delete(key)));
    return details;
  }) : muted(t("nothing_back")));
}

function looksCard(s) {
  return card(t("looks"), s.looks.length ? s.looks.map((look) => [
    el("p", null, label(t("look_" + look.what, look.version)), " ",
      el("span", {class: "muted", text: time(look.at)})),
    el("ul", null, look.parts.map((part) => el("li", null,
      chip(part.answered ? "good" : "info", t(part.answered ? "answered" : "not_answered")), " ",
      [part.feature || t("all_of_it"), ...new Set([part.model, part.agent, part.mode])].filter(Boolean).join(" · "),
      part.answered && part.answer_file ? el("div", null, code(part.answer_file)) : null)))])
    : muted(t("no_looks")));
}

function cleanupCard(s) {
  if (s.safe_mode) return card(t("cleanup"), muted(t("cleanup_hidden")));
  return card(t("cleanup"), s.cleanup_commands.length ? [muted(t("cleanup_hint")),
    s.cleanup_commands.map((command) => {
      const button = el("button", {type: "button", text: t("copy")});
      button.addEventListener("click", () => navigator.clipboard && navigator.clipboard.writeText(command)
        .then(() => { button.textContent = t("copied"); }, () => {}));
      return el("div", {class: "command"}, code(command), button);
    })] : muted(t("no_cleanup")));
}

function nextCard(s) {
  const node = card(t("next"), t("next_note") ? muted(t("next_note")) : null,
    el("ol", {class: "steps"}, s.next_steps.map((step) => el("li", {text: step}))));
  node.classList.add("wide");
  return node;
}

// What no switch turns off, and whether it holds right now, at the top of the rules wall.
function truth() {
  const s = snapshot;
  const config = s && s.config;
  const commands = (list) => list.map((command) => el("div", null, code(command)));
  const door = !s ? chip("idle", t("gate_checking")) : [
    s.safe_mode ? chip("warning", t("gate_safe")) : null,
    !s.door.ok ? chip("critical", t("gate_open")) : s.safe_mode ? null : chip("good", t("gate_locked"))];
  return [
    el("p", {id: "gate"}, label(t("gate_title")), " ", door),
    el("p", null, label(t("floor_title")), " ", t("floor_text")),
    el("div", null, label(t("tests_title")),
      config ? el("dl", {id: "tests"},
        config.fast_test.length ? [el("dt", {text: t("tests_fast")}), el("dd", null, commands(config.fast_test))] : null,
        el("dt", {text: t("tests_full")}),
        el("dd", null, config.test.length ? commands(config.test) : chip("warning", t("no_test"))))
        : muted(t(s ? "tests_unknown" : "loading")),
      muted(t("tests_note"))),
  ];
}

// --- the editor: redrawn only when the owner does something in it, or changes the language

const blank = (mode) => ({mode, name: "", role_prompt: "", agent: mode === "api" ? "api" : "", model: "", effort: "",
  command: "", api_base: "", api_key_env: "", customAgent: false, customModel: false, customEffort: false,
  ownAddress: false, paired: ["", ""]});
const added = (mode) => ({...blank(mode), drafts: {}, tools: {}});  // what each mode and tool was last set to

function editable(saved) {  // a row of the saved settings, as the editor holds it
  const row = {...added(saved.mode), ...saved, agent: saved.agent === "custom" ? "" : saved.agent};
  pairKey(row);
  return row;
}

// The server that a key would go to; the text itself while it is no address.
function hostOf(address) {
  try { return new URL(address.trim()).origin.toLowerCase(); } catch (error) { return address.trim(); }
}

// The key variable belongs to the server that the row names now.
function pairKey(row) { row.paired = [hostOf(row.api_base), row.api_key_env]; }

// Another server does not get the key of the one before: its variable is taken out, and comes back with it.
function setAddress(row, address) {
  row.api_base = address;
  const [host, variable] = row.paired;
  if (host) row.api_key_env = hostOf(address) === host ? variable : "";
}

const installed = () => (catalog ? catalog.installed : []);
const templates = () => (catalog ? catalog.api_templates : []);
const toolOf = (agent) => installed().find((tool) => tool.agent === (agent === "agy" ? "antigravity" : agent));
const bare = (address) => address.trim().replace(/\/+$/, "");
const templateOf = (row) => templates().find((found) => bare(found.api_base) === bare(row.api_base));
const toolName = (tool) => tool.label + " ("
  + (tool.where === "both" ? "Orca + CLI" : tool.where === "orca" ? "Orca" : "CLI") + ")";

function modelsOf(row) {
  if (row.mode === "api") {
    const found = templateOf(row);
    return found ? found.models.map((name) => ({id: name, label: name, efforts: []})) : [];
  }
  const tool = toolOf(row.agent);
  return tool ? tool.models : [];
}

// Each tool keeps the model and effort chosen for it; one not chosen before starts at its first (default) model.
function useTool(row, agent) {
  if (row.agent) row.tools[row.agent] = [row.model, row.effort, row.customModel, row.customEffort];
  row.agent = agent;
  const found = toolOf(agent);
  const first = found && found.models.length ? found.models[0].id : "";
  [row.model, row.effort, row.customModel, row.customEffort] = row.tools[agent] || [first, "", false, false];
}

function usePreset(row, preset) {
  row.ownAddress = false;
  row.api_base = preset.api_base;
  row.api_key_env = preset.api_key_env;
  pairKey(row);
  row.model = preset.models[0] || "";
  row.effort = "";
  row.customModel = !preset.models.length;  // the model is typed
  row.customEffort = false;
}

// Each mode keeps its own settings, so that switching back finds them; the name and role_prompt stay.
function switchMode(row, mode) {
  if (row.mode === mode) return;
  row.drafts[row.mode] = Object.fromEntries(OWN.map((key) => [key, row[key]]));
  const fresh = blank(mode);
  Object.assign(row, row.drafts[mode] || Object.fromEntries(OWN.map((key) => [key, fresh[key]])), {mode});
  changed();
  drawEditor();
}

const field = (text, control, wide) => el("label", {class: wide ? "field wide" : "field"}, el("span", {text}), control);

// A text box for row[key].
function textBox(row, key, props = {}) {
  const box = el(props.area ? "textarea" : "input", {"data-field": key, spellcheck: "false", autocomplete: "off",
    placeholder: props.placeholder, maxlength: props.max, class: props.prose ? "prose" : null});
  box.value = row[key];
  box.addEventListener("input", () => {
    row[key] = box.value;
    changed();
  });
  return box;
}

// A list to choose from, with a box under it for a value of the owner's own.
function chooser(key, text, placeholder) {
  const select = el("select", {"data-field": key});
  const box = el("input", {"data-field": "custom-" + key, spellcheck: "false", autocomplete: "off", placeholder,
    "aria-label": text});
  const node = el("div", {class: "field"}, el("label", null, el("span", {text}), select), box);
  const show = (choices, value, custom) => {
    fill(select, choices.map(([choice, words]) => el("option", {value: choice}, words)));
    select.value = custom ? CUSTOM : value;
    box.hidden = !custom;
    if (custom && box.value !== value) box.value = value;
  };
  return {node, select, box, show};
}

// The model and effort of a row: every model of its tool or preset in the list, and any other one to type.
function modelAndEffort(row) {
  const model = chooser("model", t("model"), "provider/model");
  const effort = chooser("effort", t("effort"), "effort");
  const refresh = () => {
    const models = modelsOf(row);
    // Where nothing lists a model, there is a box to type one into.
    if (catalog && (row.mode === "api" ? row.api_base : row.agent) && !models.length && !row.model) {
      row.customModel = true;
    }
    const choices = models.map((found) => [found.id,
      found.label && found.label !== found.id ? found.label + " (" + found.id + ")" : found.id]);
    if (!row.model) choices.unshift(["", t("choose_model")]);
    else if (!row.customModel && !models.some((found) => found.id === row.model)) {
      choices.unshift([row.model, row.model]);  // the saved one, which nothing lists here
    }
    model.show([...choices, [CUSTOM, CUSTOM_MODEL]], row.model, row.customModel);
    const chosen = models.find((found) => found.id === row.model);
    const levels = chosen && chosen.efforts.length ? chosen.efforts : EFFORTS;
    const efforts = [["", DEFAULT_EFFORT], ...levels.map((level) => [level, level])];
    if (row.effort && !row.customEffort && !levels.includes(row.effort)) efforts.splice(1, 0, [row.effort, row.effort]);
    effort.show([...efforts, [CUSTOM, CUSTOM_EFFORT]], row.effort, row.customEffort);
  };
  model.select.addEventListener("change", () => {
    row.customModel = model.select.value === CUSTOM;
    if (!row.customModel) {
      row.model = model.select.value;
      const found = modelsOf(row).find((one) => one.id === row.model);
      if (found && found.efforts.length && !found.efforts.includes(row.effort)) {
        row.effort = "";
        row.customEffort = false;
      }
    }
    changed();
    refresh();
  });
  model.box.addEventListener("input", () => { row.model = model.box.value; changed(); refresh(); });
  effort.select.addEventListener("change", () => {
    row.customEffort = effort.select.value === CUSTOM;
    if (!row.customEffort) row.effort = effort.select.value;
    changed();
    refresh();
  });
  effort.box.addEventListener("input", () => { row.effort = effort.box.value; changed(); });
  return {nodes: [model.node, effort.node], refresh};
}

function cliFields(kind, row) {
  const tool = chooser("agent", t("agent"), "my-agent");
  const rest = modelAndEffort(row);
  const only = el("p", {class: "muted wide", text: t("only_orca")});
  const refresh = () => {
    const found = toolOf(row.agent);
    const choices = installed().map((one) => [one.agent, toolName(one)]);
    if (!row.agent) choices.unshift(["", t("choose_tool")]);
    else if (!row.customAgent && !found) choices.unshift([row.agent, row.agent]);
    tool.show([...choices, [CUSTOM, CUSTOM_TOOL]], found && !row.customAgent ? found.agent : row.agent,
      row.customAgent);
    only.hidden = !(kind === "advisers" && found && !found.can_advise_orca && !found.can_advise_local);
    rest.refresh();
  };
  tool.select.addEventListener("change", () => {
    row.customAgent = tool.select.value === CUSTOM;
    useTool(row, row.customAgent ? "" : tool.select.value);
    changed();
    refresh();
  });
  tool.box.addEventListener("input", () => { row.agent = tool.box.value; changed(); refresh(); });
  return {nodes: [tool.node, ...rest.nodes, only], refresh};
}

function apiFields(kind, row) {
  const preset = chooser("preset", t("preset"), "");
  const badge = el("div");
  preset.node.append(badge);
  const address = el("input", {"data-field": "api_base", spellcheck: "false", autocomplete: "off",
    placeholder: "https://…"});
  address.value = row.api_base;
  const variable = el("input", {"data-field": "api_key_env", spellcheck: "false", autocomplete: "off",
    placeholder: t("api_key_example")});
  variable.value = row.api_key_env;
  const lost = el("p", {class: "hint wide", "data-field": "key-cleared"});
  const rest = modelAndEffort(row);
  const refresh = () => {
    const found = templateOf(row);
    preset.show([["", OWN_ADDRESS], ...templates().map((one) => [one.id, one.label])],
      found && !row.ownAddress ? found.id : "", false);
    const known = templates().find((one) => one.api_key_env && one.api_key_env === row.api_key_env.trim());
    fill(badge, known ? chip(known.env_present ? "good" : "warning", t(known.env_present ? "env_present" : "env_missing"))
      : !row.api_key_env && found && !found.api_key_env ? chip("idle", t("no_key")) : null);
    const cleared = row.paired[1] && !row.api_key_env && hostOf(row.api_base) !== row.paired[0];
    lost.hidden = !cleared;
    lost.textContent = cleared ? t("key_cleared", row.paired[1]) : "";
    rest.refresh();
  };
  const moved = () => {
    if (address.value === row.api_base) return;
    setAddress(row, address.value);
    variable.value = row.api_key_env;
    changed();
    refresh();
  };
  preset.select.addEventListener("change", () => {
    const chosen = templates().find((one) => one.id === preset.select.value);
    if (chosen) {
      usePreset(row, chosen);
      address.value = row.api_base;
      variable.value = row.api_key_env;
      changed();
    } else row.ownAddress = true;
    refresh();
    if (!chosen) address.focus();
  });
  address.addEventListener("input", moved);
  address.addEventListener("change", () => {
    moved();
    if (!row.paired[0]) pairKey(row);  // a key variable typed before the address belongs to it
  });
  variable.addEventListener("input", () => {
    row.api_key_env = variable.value;
    pairKey(row);
    changed();
    refresh();
  });
  const note = el("p", {class: "muted wide", text: t(kind === "lead" ? "api_note" : "api_note_" + kind)});
  return {nodes: [preset.node, field(t("api_base"), address, true), field(t("api_key_env"), variable), ...rest.nodes,
    lost, note], refresh};
}

function commandFields(row) {
  return {nodes: [
    field(t("command"), textBox(row, "command", {area: true, placeholder: 'my-agent "$VETO_PROMPT_FILE"'}), true),
    field(t("model_optional"), textBox(row, "model")),
    field(t("effort_optional"), textBox(row, "effort"))], refresh: () => {}};
}

// Up, down and delete for entry `index` of `rows`; `redraw` draws them anew.
function orderButtons(rows, index, redraw) {
  const button = (text, name, disabled, action) => el("button", {type: "button", title: t(name), "aria-label": t(name),
    "data-do": name, disabled, onclick: () => { action(); changed(); redraw(); }}, text);
  return el("div", {class: "order"},
    button("↑", "move_up", index === 0, () => rows.splice(index - 1, 0, ...rows.splice(index, 1))),
    button("↓", "move_down", index === rows.length - 1, () => rows.splice(index + 1, 0, ...rows.splice(index, 1))),
    button("✕", "delete", false, () => rows.splice(index, 1)));
}

// The card of the lead, or of writer or adviser number `index` + 1.
function roleCard(kind, row, index) {
  const modes = kind === "lead" && !editor.leadApi ? ["cli", "command"] : ["cli", "api", "command"];
  const head = el("div", {class: "rowhead"},
    kind === "lead" ? null : el("span", {class: "rank", text: "#" + (index + 1)}),
    el("div", {class: "modes", role: "group"}, modes.map((mode) => el("button", {type: "button", "data-mode": mode,
      class: row.mode === mode ? "on" : null, "aria-pressed": String(row.mode === mode),
      onclick: () => switchMode(row, mode)}, t(mode === "api" && kind === "writers" ? "mode_api_writers"
      : "mode_" + mode)))),
    kind === "lead" ? null : orderButtons(editor[kind], index, drawEditor));
  const own = row.mode === "cli" ? cliFields(kind, row) : row.mode === "api" ? apiFields(kind, row)
    : commandFields(row);
  const fields = el("div", {class: "fields"},
    field(t("name"), textBox(row, "name", {placeholder: t("name_" + kind), max: 80})),
    own.nodes,
    field(t("role_prompt"), textBox(row, "role_prompt",
      {area: true, prose: true, placeholder: t("prompt_" + kind), max: 2000}), true));
  own.refresh();
  refreshers.push(own.refresh);
  return el("div", {class: "row", "data-kind": kind}, head, fields);
}

const pending = () => muted(t(snapshot ? "needs_config" : "loading"));

function drawLead() {
  if (!editor.loaded) {
    fill($("lead"), pending());
    return;
  }
  const on = el("input", {type: "checkbox", id: "lead-on"});
  on.checked = editor.leadOn;
  on.addEventListener("change", () => { editor.leadOn = on.checked; changed(); drawEditor(); });
  fill($("lead"), el("label", {class: "switch"}, on, el("span", {text: t("lead_on")})),
    editor.leadOn ? roleCard("lead", editor.lead, 0) : null);
}

function drawPolicy() {
  fill($("policy"), !editor.loaded ? pending() : SWITCHES.map((name) => {
    const box = el("input", {type: "checkbox", "data-switch": name});
    box.checked = Boolean(editor.policy[name]);
    box.addEventListener("change", () => { editor.policy[name] = box.checked; changed(); });
    return el("label", {class: "switch"}, box, el("span", null, t("policy_" + name), " ", code(name)));
  }));
}

function ruleRow(rule, index) {
  const on = el("input", {type: "checkbox", "data-field": "enabled", "aria-label": t("rule_on"), title: t("rule_on")});
  on.checked = rule.enabled;
  const text = el("textarea", {"data-field": "text", class: "prose", rows: Math.min(6, rule.text.split("\n").length),
    maxlength: 500, "aria-label": t("rule_text")});  // a text area keeps the line breaks of a rule
  text.value = rule.text;
  const scope = el("select", {"data-field": "scope", "aria-label": t("scope"), title: t("scope")},
    SCOPES.map((value) => el("option", {value}, t("scope_" + value))));
  scope.value = rule.scope;
  const row = el("div", {class: rule.enabled ? "rule" : "rule off"}, on, text, scope,
    orderButtons(editor.rules, index, drawRules));
  on.addEventListener("change", () => {
    rule.enabled = on.checked;
    row.classList.toggle("off", !rule.enabled);
    changed();
  });
  text.addEventListener("input", () => { rule.text = text.value; changed(); });
  scope.addEventListener("change", () => { rule.scope = scope.value; changed(); });
  return row;
}

function drawRules() {
  $("rule-add").hidden = !editor.loaded;
  fill($("rules"), !editor.loaded ? pending() : editor.rules.length ? editor.rules.map(ruleRow) : muted(t("no_rules")));
  fill($("examples"), EXAMPLES.map((key) => el("button", {type: "button", onclick: () => addRule(t(key))},
    "+ " + t(key))));
}

// True if `text` is a new rule now.
function addRule(text) {
  const words = text.trim();
  if (!editor.loaded || !words || editor.rules.some((rule) => rule.text === words)) return false;
  editor.rules.push({id: "", text: words, enabled: true, scope: "all"});  // veto gives the id
  changed();
  drawRules();
  return true;
}

function addTyped() {
  if (addRule($("new-rule").value)) $("new-rule").value = "";
}

function drawSettings() {  // what needs the saved settings
  drawLead();
  drawPolicy();
  drawRules();
}

function drawEditor() {
  refreshers = [];
  drawSettings();
  for (const kind of ["writers", "advisers"]) {
    const rows = editor[kind];
    fill($(kind), el("h3", {text: t(kind + "_title")}), muted(t(kind + "_note")),
      rows.length ? rows.map((row, index) => roleCard(kind, row, index)) : muted(t("no_rows")),
      el("button", {type: "button", "data-add": kind, onclick: () => add(kind)}, t("add_" + kind)));
  }
}

function add(kind) {
  editor[kind].push(added("cli"));
  changed();
  drawEditor();
  const cards = $(kind).querySelectorAll(".row");
  cards[cards.length - 1].scrollIntoView({block: "nearest"});
}

function loadEditor(config) {
  editor.writers = config.writers.map(editable);
  editor.advisers = config.advisers.map(editable);
  editor.leadOn = Boolean(config.lead);
  editor.lead = config.lead ? editable(config.lead) : added("cli");
  editor.leadApi = editor.lead.mode === "api";  // offered only where the file has it
  editor.policy = {...config.policy};
  editor.rules = config.rules.map((rule) => ({...rule}));
  $("language").value = config.language;
  editor.read = savedParts(config);
  editor.loaded = true;
  editor.dirty = false;
  $("no-config").hidden = true;
  drawEditor();
  drawNote();
}

function changed() {
  editor.dirty = true;
  editor.note = null;
  drawNote();
}

// What stands next to the save button, and whether saving is possible. The note is drawn only when it
// changes, or a screen reader would say it again every few seconds.
function drawNote() {
  const off = Boolean(snapshot) && snapshot.config_readable === false;
  $("save").disabled = editor.saving || !snapshot || off;
  const stale = editor.loaded && Boolean(snapshot && snapshot.config) && savedParts(snapshot.config) !== editor.read;
  // A failure or "saving" stays; "saved" gives way to what has happened to the file since.
  const note = editor.note && editor.note[0] !== "good" ? editor.note
    : off ? ["critical", "unreadable"] : stale ? ["warning", "stale"]
      : editor.note || (editor.dirty ? ["warning", "unsaved"] : null);
  const shown = note && [note[0], t(...note.slice(1))];
  if (JSON.stringify(shown) === noted) return;
  noted = JSON.stringify(shown);
  fill($("save-status"), shown && chip(...shown));
}

// A row as it is sent: only what its mode uses, so that the settings of two modes never meet.
function clean(row) {
  const out = {mode: row.mode};
  for (const name of ["name", "role_prompt", ...FIELDS[row.mode]]) {
    const value = String(row[name] || "").trim();
    if (value) out[name] = value;
  }
  if (row.mode === "api") out.agent = "api";
  return out;
}

function payload() {
  const out = {writers: editor.writers.map(clean), advisers: editor.advisers.map(clean)};
  const language = $("language").value.trim();
  if (language) out.language = language;
  if (editor.loaded) {  // what could not be read stays as the file has it
    out.lead = editor.leadOn ? clean(editor.lead) : null;
    out.policy = {...editor.policy};
    out.rules = editor.rules.map(({id, text, enabled, scope}) => ({id, text, enabled, scope}));
  }
  return out;
}

async function save() {
  if (editor.saving) return;
  const sent = JSON.stringify(payload());
  editor.saving = true;
  editor.note = ["info", "saving"];
  drawNote();
  let note = null;
  try {
    const {code, data} = await api("/api/config",
      {method: "POST", headers: {"Content-Type": "application/json"}, body: sent});
    if (code === 200 && data && data.ok) {
      generation += 1;
      snapshot = {...snapshot, config: data.config};
      editor.read = savedParts(data.config);  // the file holds what was sent, so this is no change from elsewhere
      if (JSON.stringify(payload()) === sent) {  // not edited while it was being saved
        loadEditor(data.config);
        note = ["good", "saved"];
      }
      poll();
    } else note = ["critical", "save_failed", (data && data.error) || code];
  } catch (error) {
    note = ["critical", "save_failed", t("gone")];
  }
  editor.saving = false;
  editor.note = note;
  drawNote();
}

async function reload() {
  let note;
  try {
    const {code, data} = await api("/api/status");
    if (code === 200 && data && data.config) {
      generation += 1;
      snapshot = data;
      loadEditor(data.config);
      note = ["good", "reloaded"];
    } else note = ["critical", "reload_failed", (data && (data.config_error || data.error)) || code];
  } catch (error) {
    note = ["critical", "reload_failed", t("gone")];
  }
  editor.note = note;
  drawNote();
}

// --- what is on this computer, to choose from

async function detect() {
  if (detecting) return;
  detecting = true;
  problem = "";
  drawCatalog();
  try {
    const {code, data} = await api("/api/catalog");
    if (code === 200 && data) catalog = data;
    else problem = (data && data.error) || String(code);
  } catch (error) {
    problem = t("gone");
  }
  detecting = false;
  drawCatalog();
  for (const refresh of refreshers) refresh();  // the rows keep what is chosen and typed in them
}

function drawCatalog() {
  $("refresh").disabled = detecting;
  const names = installed().map(toolName).join(lang === "zh" ? "、" : ", ");
  $("catalog-note").textContent = detecting ? t("detecting") : problem ? t("catalog_failed", problem)
    : !catalog ? "" : (names ? t("found", names) : t("nothing_installed")) + " " + t("refresh_hint");
}

function setLanguage(next) {
  lang = next;
  document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  for (const node of document.querySelectorAll("[data-i18n]")) node.textContent = t(node.dataset.i18n);
  $("new-rule").placeholder = t("rule_new");
  $("lang").textContent = lang === "zh" ? "English" : "中文";
  drawCatalog();
  drawEditor();
}

$("lang").addEventListener("click", () => {
  picked = true;
  setLanguage(lang === "zh" ? "en" : "zh");
  drawStatus();
});
$("save").addEventListener("click", save);
$("reload").addEventListener("click", reload);
$("refresh").addEventListener("click", detect);
$("language").addEventListener("input", changed);
$("add-rule").addEventListener("click", addTyped);
$("new-rule").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.isComposing) addTyped();  // Enter also ends an input method's word
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
setLanguage(lang);
drawNote();
poll();
detect();
})();
</script>
</body>
</html>
""".encode()
if osutil.WINDOWS:  # the owner's command runs in cmd.exe there, which writes a variable as %NAME%
    PAGE = PAGE.replace(b'"$VETO_PROMPT_FILE"', b'"%VETO_PROMPT_FILE%"')
