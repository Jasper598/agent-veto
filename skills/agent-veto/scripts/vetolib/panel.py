"""veto panel (handbook 7, item 22): a page on this computer that shows how the project stands and lets
the owner choose who writes and who gives advice.

It listens on 127.0.0.1 only. Each start makes a new key: the link that is printed carries it, and the
page takes it out of the address bar and sends it back in the X-Veto-Token header. Every request has to
name this server in its Host header, and a change in its Origin header too, so that no other website can
reach it through the owner's browser (not by DNS rebinding either). No request is logged, because the
link holds the key.

The page reads status.snapshot() and agents.discover_catalog(), and all it can change is the roles:
[[writers]], [[advisers]] and language (config.save_roles()). Whatever needs the owner's yes stays with
veto's commands.
"""

import hmac
import json
import secrets
import signal
import socket
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from vetolib import config, leaks, osutil, status
from vetolib.repo import Attention, Repo

MAX_BODY = 256 * 1024  # bytes of a request that saves the roles
DRAINED = 4 * MAX_BODY  # bytes of a refused request that are still read, so that the answer gets through
ROLES = ("writers", "advisers", "language")
ROW = tuple(config.Agent("", "").to_dict())  # "mode" and the settings of one role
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
    # Ctrl-Break, which Windows also sends to stop a group of processes, ends it as Ctrl-C does.
    if hasattr(signal, "SIGBREAK") and threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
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
            writers, advisers, language = _roles(data)
            with self.server.saving:
                saved = config.save_roles(Repo(self.server.repo.root), writers=writers, advisers=advisers,
                                          language=language)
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


def _roles(data):
    """(writers, advisers, language or None) of what the page sent. Raises Attention for anything else:
    the page changes the roles only, never what the door checks."""
    if not isinstance(data, dict):
        raise Attention("the request has to hold writers, advisers and, if wanted, language")
    for name in data:
        if name not in ROLES:
            raise Attention("%s cannot be changed here: only writers, advisers and language can" % _named(name))
    rows = {}
    for name in ("writers", "advisers"):
        entries = data.get(name)
        if not isinstance(entries, list) or not entries:
            raise Attention("%s must be a list of one or more rows" % name)
        rows[name] = [_row(entry, "%s[%d]" % (name, number)) for number, entry in enumerate(entries, 1)]
    language = data.get("language")
    if language is not None and not isinstance(language, str):
        raise Attention("language must be the name of a language")
    return rows["writers"], rows["advisers"], (language or "").strip() or None


def _row(entry, where):
    """One row as it goes to config.save_roles(), which checks what it holds."""
    if not isinstance(entry, dict):
        raise Attention("%s must be an object" % where)
    for name in entry:
        if name not in ROW:
            raise Attention("%s.%s cannot be set: a role holds only %s" % (where, _named(name), ", ".join(ROW)))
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
.badge { border: 1px solid var(--accent); border-radius: 4px; padding: 0 5px; font-size: 11px; }
button, input, select, textarea { font: inherit; color: var(--ink); background: var(--surface);
  border: 1px solid var(--line); border-radius: 6px; padding: 4px 9px; }
button { cursor: pointer; }
button:hover:not(:disabled) { border-color: var(--accent); }
button:disabled { opacity: 0.45; cursor: default; }
button.primary, .modes button.on { background: var(--accent); border-color: var(--accent); color: #ffffff;
  font-weight: 600; }
input, select, textarea { width: 100%; min-width: 0; }
textarea { min-height: 54px; resize: vertical; font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
.row { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; margin: 8px 0; }
.rowhead { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.rank { font-weight: 700; min-width: 1.4em; }
.modes { display: flex; flex-wrap: wrap; gap: 4px; }
.order { margin-left: auto; display: flex; gap: 4px; }
.fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr)); gap: 8px;
  margin-top: 8px; align-items: end; }
.field span, .pick span { display: block; color: var(--muted); font-size: 12px; }
.field.wide, .envline { grid-column: 1 / -1; }
#roles > .field { display: block; max-width: 340px; margin: 12px 0 0; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
.group { border-top: 1px solid var(--line); margin-top: 16px; padding-top: 4px; }
.group.apis { border-top-style: dashed; }
.grouphead { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; }
.tools { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 250px), 1fr)); gap: 10px; }
.tool { border: 1px solid var(--line); border-radius: 8px; padding: 6px 10px 10px; min-width: 0; }
.group.apis .tool { border-style: dashed; }
.pick { display: grid; gap: 6px; }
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
    <div id="writers"></div>
    <div id="advisers"></div>
    <label class="field"><span data-i18n="language"></span><input id="language" spellcheck="false" autocomplete="off"></label>
    <div class="actions">
      <button type="button" class="primary" id="save" data-i18n="save"></button>
      <button type="button" id="reload" data-i18n="reload"></button>
      <span id="save-status" role="status"></span>
    </div>
    <p class="muted" data-i18n="comments_note"></p>
    <div class="group">
      <div class="grouphead">
        <h3 data-i18n="installed_title"></h3>
        <button type="button" id="refresh" data-i18n="refresh"></button>
      </div>
      <p class="muted" id="catalog-note"></p>
      <div id="installed" class="tools"></div>
    </div>
    <div class="group apis">
      <h3 data-i18n="api_title"></h3>
      <p class="muted" data-i18n="api_note"></p>
      <div id="apis" class="tools"></div>
    </div>
  </section>
  <datalist id="tools"></datalist>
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
    safe_how: "Only the owner can end it: veto init --yes --said '<the owner's exact words>' (or --item <n>).",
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
    untested: "NOT tested",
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
    roles_note: "Only writers, advisers and language are saved here; the test command and the other settings stay as they are. Starting, letting in and releasing are still decided in chat.",
    no_config: "The saved roles cannot be read now (see above). New rows can still be filled in and saved.",
    config_back: "The saved roles can be read now. “Reload saved config” shows them and drops the unsaved rows.",
    writers_title: "Writers (the lead uses the first one)",
    advisers_title: "Advisers (in order: the next one only when the one before cannot)",
    add_writers: "+ Add Writer",
    add_advisers: "+ Add Adviser",
    no_rows: "None yet.",
    mode_cli: "Local tool (CLI)",
    mode_api: "Compatible API",
    mode_command: "Custom command",
    agent: "Tool",
    model: "Model",
    effort: "Effort",
    command: "Command",
    model_optional: "Model (optional)",
    effort_optional: "Effort (optional)",
    api_base: "API address (api_base)",
    api_key_env: "Key variable api_key_env (optional)",
    move_up: "Move up",
    move_down: "Move down",
    delete: "Delete",
    language: "Language of the advice (language)",
    save: "Save Roles",
    reload: "↺ Reload saved config",
    saving: "Saving…",
    saved: "Saved. The writers apply from the next task.",
    save_failed: "Not saved: {0}",
    reload_failed: "Not reloaded: {0}",
    reloaded: "Reloaded from config.toml.",
    unsaved: "Unsaved changes",
    comments_note: "Saving rewrites config.toml: comments written by hand are not kept.",
    installed_title: "Installed on this computer",
    refresh: "↻ Refresh tools",
    detecting: "Looking for tools…",
    catalog_failed: "Looking for tools failed: {0}",
    refresh_hint: "Something missing? The first question to Orca can time out: try Refresh.",
    nothing_installed: "No tool found yet.",
    only_orca: "can only give advice inside Orca",
    add_as_writer: "Add as writer",
    add_as_adviser: "Add as adviser",
    custom_model: "Custom…",
    default_effort: "default",
    api_title: "OpenAI-compatible API presets (advisers only)",
    api_note: "The settings file holds only the name of the environment variable, never the key. An API adviser gets the plan and this version's diff; to let DeepSeek or GLM open the older files of the whole repository, connect them through OpenCode above.",
    api_key_example: "e.g. DEEPSEEK_API_KEY",
    env_present: "set in this panel's environment",
    env_missing: "not set here: set it before the adviser is asked",
    no_key: "no key needed",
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
    safe_how: "只有主人能解除：主人点头后运行 veto init --yes --said '<主人的原话>'（或 --item <n>）。",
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
    roles_note: "这里只保存 writers、advisers 和 language；测试命令等其他设置原样保留。开工、放行、打标签仍在聊天里拍板。",
    no_config: "现在读不到已存的角色（见上方提示）。仍可以在这里填好新的行再保存。",
    config_back: "现在能读到已存的角色了。点“重新载入当前已存配置”可以看到它们，未保存的行会丢掉。",
    writers_title: "写代码的 AI（负责人用第一个）",
    advisers_title: "提意见的 AI（按顺序：前一个不行才换下一个）",
    add_writers: "+ 添加写代码 AI",
    add_advisers: "+ 添加提意见 AI",
    no_rows: "还没有。",
    mode_cli: "本机工具 CLI",
    mode_api: "直连兼容 API",
    mode_command: "自定义命令 Command",
    agent: "工具",
    model: "模型",
    effort: "强度",
    command: "命令",
    model_optional: "模型（可不填）",
    effort_optional: "强度（可不填）",
    api_base: "接口地址 api_base",
    api_key_env: "密钥变量名 api_key_env（可空）",
    move_up: "上移",
    move_down: "下移",
    delete: "删除",
    language: "意见用什么语言写（language）",
    save: "保存角色设置",
    reload: "↺ 重新载入当前已存配置",
    saving: "正在保存…",
    saved: "已保存。写代码的 AI 从下一次派活起生效。",
    save_failed: "没有保存：{0}",
    reload_failed: "没有重新载入：{0}",
    reloaded: "已从 config.toml 重新载入。",
    unsaved: "有未保存的改动",
    comments_note: "保存会重写 config.toml，手写的注释不保留。",
    installed_title: "本机已装好可用的工具",
    refresh: "↻ 重新探测本机工具",
    detecting: "正在探测本机工具…",
    catalog_failed: "探测失败：{0}",
    refresh_hint: "少了什么？第一次问 Orca 可能超时，点“重新探测”再试。",
    nothing_installed: "还没探测到工具。",
    only_orca: "提意见只能在 Orca 里",
    add_as_writer: "加为写代码 AI",
    add_as_adviser: "加为提意见 AI",
    custom_model: "自定义…",
    default_effort: "默认",
    api_title: "直连兼容 API 模板（只用于提意见）",
    api_note: "配置文件只存环境变量名，绝不存真实密钥。直连 API 会发送计划与本次代码改动对比；若想让 DeepSeek / GLM 自己在本地翻阅全库旧文件，可在上方选 OpenCode 接入。",
    api_key_example: "例如 DEEPSEEK_API_KEY",
    env_present: "当前面板环境已检测到该变量",
    env_missing: "未检测到，审阅调用前需在环境变量设置",
    no_key: "无需密钥",
  },
};

const POLL_MS = 4000;
const ICONS = {good: "✓", warning: "!", critical: "✕", info: "•", idle: "–"};
const TOOLS = ["claude", "codex", "opencode", "opencode2", "antigravity", "cursor"];
const FIELDS = {cli: ["agent", "model", "effort"], command: ["command", "agent", "model", "effort"],
  api: ["model", "effort", "api_base", "api_key_env"]};

let lang = /^zh/i.test(navigator.language || "") ? "zh" : "en";
let picked = false;  // the language button was used
let snapshot = null;
let trouble = null;  // why the status cannot be had: a text key and its value
let drawn = "";  // what the status part was drawn from
let catalog = null;
let problem = "";  // why the catalog cannot be had
let detecting = false;
let polling = false;
let timer = 0;
let suggesters = [];  // of the rows of the editor, to run again when the catalog arrives
const unfolded = new Set();  // the branches sent back whose details are open
const editor = {writers: [], advisers: [], loaded: false, dirty: false, saving: false, note: null};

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
  try {
    const {code, data} = await api("/api/status");
    if (code === 200 && data) {
      snapshot = data;
      trouble = null;
    } else trouble = code === 403 ? ["forbidden"] : ["server", (data && data.error) || code];
  } catch (error) {
    trouble = ["gone"];
  }
  polling = false;
  try { drawStatus(); } finally { timer = setTimeout(poll, POLL_MS); }
}

// Draws the upper part only. The role editor is filled from the first settings that can be read, and
// after that no answer of the server touches it.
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
  const seen = JSON.stringify([lang, trouble, snapshot && {...snapshot, checked_at: null}]);
  if (seen === drawn) return;  // nothing new, so what is unfolded or selected stays
  drawn = seen;
  fill($("banners"), banners());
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
  return [what, time(last.at), last.tested ? t("tested") : t("untested")].join(" · ");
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

// --- the role editor: redrawn only when the owner does something here

const blank = (mode) => ({mode, agent: mode === "api" ? "api" : "", model: "", effort: "", command: "",
  api_base: "", api_key_env: ""});

function loadEditor(config) {
  const copy = (row) => ({...blank(row.mode), ...row, agent: row.agent === "custom" ? "" : row.agent});
  editor.writers = config.writers.map(copy);
  editor.advisers = config.advisers.map(copy);
  $("language").value = config.language;
  editor.loaded = true;
  editor.dirty = false;
  $("no-config").hidden = true;
  drawEditor();
}

function changed() {
  editor.dirty = true;
  editor.note = null;
  drawNote();
}

// A row as it is sent: only what its mode uses, so that the settings of two modes never meet.
function clean(row) {
  const out = {mode: row.mode};
  for (const name of FIELDS[row.mode]) {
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
  return out;
}

function modelsFor(row) {
  if (!catalog) return [];
  if (row.mode === "api") {
    const found = catalog.api_templates.find((template) => template.api_base === row.api_base.trim());
    return found ? found.models.map((name) => ({id: name, label: name, efforts: []})) : [];
  }
  const agent = row.agent.trim() === "agy" ? "antigravity" : row.agent.trim();
  const found = catalog.installed.find((tool) => tool.agent === agent);
  return found ? found.models : [];
}

function envChip(variable) {
  const found = catalog && catalog.api_templates.find((template) =>
    template.api_key_env && template.api_key_env === variable.trim());
  return found ? chip(found.env_present ? "good" : "warning", t(found.env_present ? "env_present" : "env_missing"))
    : null;
}

function rowNode(kind, row, index) {
  const id = kind + "-" + index;
  const models = el("datalist", {id: id + "-models"});
  const efforts = el("datalist", {id: id + "-efforts"});
  const badge = el("div", {class: "envline"});
  const suggest = (typing) => {
    const found = modelsFor(row);
    if (typing !== "model") {
      fill(models, found.map((model) => el("option", {value: model.id}, model.label !== model.id ? model.label : "")));
    }
    const chosen = found.find((model) => model.id === row.model);
    const levels = chosen && chosen.efforts.length ? chosen.efforts : ["low", "medium", "high"];
    fill(efforts, levels.map((level) => el("option", {value: level})));
    fill(badge, row.mode === "api" ? envChip(row.api_key_env) : null);
  };
  const field = (name, text, options = {}) => {
    const box = el(options.area ? "textarea" : "input", {spellcheck: "false", autocomplete: "off",
      list: options.list, placeholder: options.placeholder});
    box.value = row[name] || "";
    box.addEventListener("input", () => {
      row[name] = box.value;
      changed();
      suggest(name);
    });
    return el("label", {class: options.wide ? "field wide" : "field"}, el("span", {text}), box);
  };
  const fields = el("div", {class: "fields"});
  if (row.mode === "cli") {
    fill(fields, field("agent", t("agent"), {list: "tools", placeholder: "claude"}),
      field("model", t("model"), {list: id + "-models"}),
      field("effort", t("effort"), {list: id + "-efforts", placeholder: t("default_effort")}));
  } else if (row.mode === "api") {
    fill(fields, field("api_base", t("api_base"), {placeholder: "https://…", wide: true}),
      field("api_key_env", t("api_key_env"), {placeholder: t("api_key_example")}),
      field("model", t("model"), {list: id + "-models"}),
      field("effort", t("effort_optional"), {list: id + "-efforts"}), badge);
  } else {
    fill(fields, field("command", t("command"), {area: true, wide: true, placeholder: 'my-agent "$VETO_PROMPT_FILE"'}),
      field("model", t("model_optional")), field("effort", t("effort_optional")));
  }
  suggest();
  suggesters.push(suggest);
  const order = (text, name, disabled, action) =>
    el("button", {type: "button", title: t(name), "aria-label": t(name), disabled, onclick: action}, text);
  const modes = kind === "writers" ? ["cli", "command"] : ["cli", "api", "command"];
  return el("div", {class: "row"},
    el("div", {class: "rowhead"},
      el("span", {class: "rank", text: String(index + 1)}),
      el("div", {class: "modes", role: "group"}, modes.map((mode) => el("button", {type: "button",
        class: row.mode === mode ? "on" : null, "aria-pressed": String(row.mode === mode),
        onclick: () => switchMode(kind, index, mode)}, t("mode_" + mode)))),
      el("div", {class: "order"},
        order("↑", "move_up", index === 0, () => move(kind, index, -1)),
        order("↓", "move_down", index === editor[kind].length - 1, () => move(kind, index, 1)),
        order("✕", "delete", false, () => remove(kind, index)))),
    fields, models, efforts);
}

function drawEditor() {
  suggesters = [];
  for (const kind of ["writers", "advisers"]) {
    const rows = editor[kind];
    fill($(kind), el("h3", {text: t(kind + "_title")}),
      rows.length ? rows.map((row, index) => rowNode(kind, row, index)) : muted(t("no_rows")),
      el("button", {type: "button", onclick: () => add(kind, blank("cli"))}, t("add_" + kind)));
  }
  drawNote();
}

function switchMode(kind, index, mode) {
  const row = editor[kind][index];
  if (row.mode === mode) return;
  editor[kind][index] = {...blank(mode), model: row.model, effort: row.effort};  // these mean the same in every mode
  changed();
  drawEditor();
}

function move(kind, index, by) {
  const rows = editor[kind];
  rows.splice(index + by, 0, ...rows.splice(index, 1));
  changed();
  drawEditor();
}

function remove(kind, index) {
  editor[kind].splice(index, 1);
  changed();
  drawEditor();
}

function add(kind, row) {
  editor[kind].push(row);
  changed();
  drawEditor();
  const rows = $(kind).querySelectorAll(".row");
  rows[rows.length - 1].scrollIntoView({block: "nearest"});
}

function drawNote() {
  const note = editor.note;
  fill($("save-status"), note ? chip(note[0], t(...note.slice(1)))
    : editor.dirty ? chip("warning", t("unsaved")) : null);
  $("save").disabled = editor.saving;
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
      loadEditor(data.config);
      note = ["good", "reloaded"];
    } else note = ["critical", "reload_failed", (data && (data.config_error || data.error)) || code];
  } catch (error) {
    note = ["critical", "reload_failed", t("gone")];
  }
  editor.note = note;
  drawNote();
}

// --- what is on this computer, to fill the editor from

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
  for (const suggest of suggesters) suggest();  // the rows keep what is typed in them
}

// A model and an effort to choose, or to type where the list does not have it.
function picker(models) {
  const select = el("select", null, models.map((model) => el("option", {value: model.id}, model.label)),
    el("option", {value: ""}, t("custom_model")));
  const typed = el("input", {spellcheck: "false", placeholder: "provider/model", "aria-label": t("model")});
  const effort = el("select", {"aria-label": t("effort")});
  const typedEffort = el("input", {spellcheck: "false", placeholder: t("default_effort"), "aria-label": t("effort")});
  const sync = () => {
    const found = models.find((model) => model.id === select.value);
    typed.hidden = Boolean(found);
    const levels = found ? found.efforts : [];
    fill(effort, el("option", {value: ""}, t("default_effort")),
      levels.map((level) => el("option", {value: level}, level)));
    effort.hidden = !levels.length;
    typedEffort.hidden = Boolean(levels.length);
  };
  select.addEventListener("change", sync);
  sync();
  return {
    node: el("div", {class: "pick"}, el("label", null, el("span", {text: t("model")}), select), typed,
      el("label", null, el("span", {text: t("effort")}), effort, typedEffort)),
    value: () => ({model: typed.hidden ? select.value : typed.value.trim(),
      effort: (effort.hidden ? typedEffort.value : effort.value).trim()}),
  };
}

function toolCard(tool) {
  const pick = picker(tool.models);
  const use = (kind) => add(kind, {...blank("cli"), agent: tool.agent, ...pick.value()});
  return el("div", {class: "tool"},
    el("p", null, el("strong", {text: tool.label}), " ",
      tool.where !== "cli" ? el("span", {class: "badge", text: "Orca"}) : null, " ",
      tool.where !== "orca" ? el("span", {class: "badge", text: "CLI"}) : null),
    !tool.can_advise_orca && !tool.can_advise_local ? muted(t("only_orca")) : null,
    pick.node,
    el("div", {class: "actions"},
      el("button", {type: "button", onclick: () => use("writers")}, t("add_as_writer")),
      el("button", {type: "button", onclick: () => use("advisers")}, t("add_as_adviser"))));
}

function apiCard(template) {
  const pick = picker(template.models.map((name) => ({id: name, label: name, efforts: []})));
  return el("div", {class: "tool"},
    el("p", null, el("strong", {text: template.label})),
    el("p", null, code(template.api_base)),
    el("p", null, template.api_key_env ? [code(template.api_key_env), " ",
      chip(template.env_present ? "good" : "warning", t(template.env_present ? "env_present" : "env_missing"))]
      : chip("idle", t("no_key"))),
    pick.node,
    el("div", {class: "actions"}, el("button", {type: "button", onclick: () => add("advisers",
      {...blank("api"), api_base: template.api_base, api_key_env: template.api_key_env, ...pick.value()})},
      t("add_as_adviser"))));
}

function drawCatalog() {
  $("refresh").disabled = detecting;
  $("catalog-note").textContent = detecting ? t("detecting") : problem ? t("catalog_failed", problem)
    : t("refresh_hint");
  const installed = catalog ? catalog.installed : [];
  fill($("installed"), installed.map(toolCard),
    catalog && !installed.length ? muted(t("nothing_installed")) : null);
  fill($("apis"), catalog ? catalog.api_templates.map(apiCard) : null);
  fill($("tools"), [...new Set([...installed.map((tool) => tool.agent), ...TOOLS])]
    .map((agent) => el("option", {value: agent})));
}

function setLanguage(next) {
  lang = next;
  document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  for (const node of document.querySelectorAll("[data-i18n]")) node.textContent = t(node.dataset.i18n);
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
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
setLanguage(lang);
poll();
detect();
})();
</script>
</body>
</html>
""".encode()
if osutil.WINDOWS:  # the owner's command runs in cmd.exe there, which writes a variable as %NAME%
    PAGE = PAGE.replace(b'"$VETO_PROMPT_FILE"', b'"%VETO_PROMPT_FILE%"')
