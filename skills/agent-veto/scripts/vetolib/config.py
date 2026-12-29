"""The settings in .shared_agent/config.toml (handbook appendix A), and its path patterns.

Each [[writers]] and [[advisers]] table says one way to reach an AI (see Agent). A key never goes into
the file: an "api" row names the environment variable that holds it, and only asking that adviser reads
the variable, so load() works where no key is set. An error about such a table names the row and the
setting, never its value: a value may be a key that somebody pasted.
"""

import json
import os
import re
import sys
import tomllib
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from vetolib import leaks  # leaks imports this module too, for matches(): neither is used before a call
from vetolib.repo import Attention, Unforeseen
from vetolib.state import replace_file

PATH = ".shared_agent/config.toml"
# The AI tools that veto knows by name, as Orca calls them ("agy" is the command of Antigravity).
TOOLS = ("claude", "codex", "opencode", "opencode2", "antigravity", "agy", "cursor")
LOOPBACK = ("127.0.0.1", "localhost", "::1")  # the only hosts that may be reached without HTTPS


@dataclass(frozen=True)
class Agent:
    """One entry of `writers` or `advisers`. Its mode says how it is reached: "cli" (a tool that veto
    or Orca knows, by `agent` and `model`), "command" (the owner's own command) or "api" (an
    OpenAI-compatible address, for advisers only). What a mode does not use is ""."""

    agent: str
    model: str
    effort: str = ""
    command: str = ""
    api_base: str = ""
    api_key_env: str = ""

    @property
    def mode(self):
        return "api" if self.api_base else "command" if self.command else "cli"

    def to_dict(self):
        return {"mode": self.mode, "agent": self.agent, "model": self.model, "effort": self.effort,
                "command": self.command, "api_base": self.api_base, "api_key_env": self.api_key_env}


@dataclass(frozen=True)
class Config:
    """The settings under their names in the file. Lists are lists; missing optional ones are []."""

    base: str
    test: list
    test_minutes: float
    language: str
    writers: list  # of Agent, at least one
    advisers: list  # of Agent, at least one
    setup: list
    secrets_ok: list
    generated: list


def _text(value):
    return isinstance(value, str) and value.strip() != ""


def _texts(value):
    return isinstance(value, list) and all(_text(item) for item in value)


def _minutes(value):
    return type(value) in (int, float) and 0 < value <= sys.float_info.max  # not inf, not nan


def _tables(value):
    return isinstance(value, list) and value != [] and all(isinstance(item, dict) for item in value)


_SETTINGS = {
    "base": (_text, "a branch name"),
    "test": (_texts, "a list of commands, [] if there are no tests"),
    "test_minutes": (_minutes, "a finite number above 0"),
    "language": (_text, "the name of a language"),
    "writers": (_tables, "one or more [[writers]] tables"),
    "advisers": (_tables, "one or more [[advisers]] tables"),
    "setup": (_texts, "a list of commands"),
    "secrets_ok": (_texts, "a list of path patterns"),
    "generated": (_texts, "a list of path patterns"),
}
_OPTIONAL = ("setup", "secrets_ok", "generated")
_ROW = {"agent": "the name of an AI tool", "model": "a model name", "effort": "an effort level",
        "command": "a shell command", "api_base": "an https:// address",
        "api_key_env": "the name of an environment variable"}
_SECRET_NAME = re.compile(r"(?i)api[_-]?key|token|secret|passw|^key$")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# What a line that names the variable of a key looks like, also in a file that cannot be read as TOML.
_NAMES_A_KEY = re.compile(r"""api_key_env\s*=\s*["']([A-Za-z_][A-Za-z0-9_]*)["']""")
_HOST_AND_PORT = re.compile(r"(?:\[[0-9A-Fa-f:.%]+\]|[^\[\]:@\\/?#]+)(?::[0-9]{0,5})?")
_KEYS = "store only the environment variable name in api_key_env, never a raw key"


def _control(value, keep=""):
    return any(unicodedata.category(c) in ("Cc", "Cs") and c not in keep for c in value)


def api_base_problem(url):
    """What is wrong with `url` as the address of an OpenAI-compatible API, or None. Only HTTPS may
    leave this computer."""
    if _control(url) or any(c.isspace() for c in url):
        return "holds spaces or control characters"
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port  # .port raises for what is no number
    except ValueError:
        return "is not an address"
    if "@" in parts.netloc:
        return "holds a user name or password: %s" % _KEYS
    if not host or not _HOST_AND_PORT.fullmatch(parts.netloc):
        return "names no host"
    if "?" in url or "#" in url:
        return 'must not hold "?" or "#"'
    if parts.scheme != "https" and not (parts.scheme == "http" and host in LOOPBACK):
        return "must start with https:// (http:// only for this computer: 127.0.0.1, localhost or [::1])"
    return None


def _role(table, where, writer):
    """The Agent of one [[writers]] or [[advisers]] table. `where` names it, like "advisers[2]"."""
    def wrong(what):
        raise Attention("%s: %s%s" % (PATH, where, what))

    for name in table:
        if name not in _ROW:
            shown = "***" if leaks.has_secret_text(name) else name
            if _SECRET_NAME.search(name):
                wrong(".%s is not a setting: %s" % (shown, _KEYS))
            raise Attention("%s: unknown setting %s.%s" % (PATH, where, shown))
    values = dict.fromkeys(_ROW, "")
    for name, wanted in _ROW.items():
        if name not in table:
            continue
        value = table[name]
        if not isinstance(value, str):
            wrong(".%s must be %s, in quotes" % (name, wanted))
        kind = leaks.has_secret_text(value)
        if kind:
            wrong(".%s looks like it holds a key or password (%s): %s" % (name, kind, _KEYS))
        if value and not value.strip():
            wrong(".%s must not be blank" % name)
        if _control(value, "\n\r\t" if name == "command" else ""):
            wrong(".%s must not hold control characters" % name)
        values[name] = value

    agent, model = values["agent"], values["model"]
    command, base, variable = values["command"], values["api_base"], values["api_key_env"]
    if writer and (base or variable or agent == "api"):
        wrong(": a writer has to change files in its own workspace, which an HTTP chat endpoint (api_base) cannot "
              "do. Name a tool that can, such as opencode with that model, or give it a command.")
    if base and command:
        wrong(": it has both command and api_base: keep only the one that it is to use")
    if variable and not base:
        wrong(".api_key_env only goes with api_base")
    if agent == "api" and not base:
        wrong('.agent "api" needs api_base')
    if agent == "custom" and not command:
        wrong('.agent "custom" needs a command')
    if base and agent in TOOLS:
        wrong(": agent names a tool on this computer and api_base an address on a server: keep only one")
    mode = "api" if base else "command" if command else "cli"
    if mode == "cli" and not agent:
        wrong(".agent is missing")
    if mode != "command" and not model:
        wrong(".model is missing")
    if variable and not _ENV_NAME.fullmatch(variable):
        wrong(".api_key_env must be the name of an environment variable (letters, digits and _), not the key itself")
    if base:
        problem = api_base_problem(base)
        if problem:
            wrong(".api_base " + problem)
    if mode == "cli" and agent == "agy":
        agent = "antigravity"
    return Agent(agent or ("api" if mode == "api" else "custom"), model, values["effort"], command, base, variable)


def _verify(table, settings, optional, where):
    for name in table:
        if name not in settings:
            raise Attention("%s: unknown setting %s%s" % (PATH, where, leaks.blanked(name)))
    for name, (fits, wanted) in settings.items():
        if name not in table:
            if name not in optional:
                raise Attention("%s: %s%s is missing" % (PATH, where, name))
        elif not fits(table[name]):
            given = "" if name in ("writers", "advisers") else ", not %s" % leaks.blanked(repr(table[name]))
            raise Attention("%s: %s%s must be %s%s" % (PATH, where, name, wanted, given))


def _read(repo):
    """What the settings file of `repo` holds, as tomllib reads it."""
    try:  # utf-8-sig: Notepad and PowerShell on Windows put a mark at the start of what they save
        return tomllib.loads((repo.root / PATH).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise Attention("there is no %s. Run: veto init" % PATH) from None
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise Attention("%s cannot be read: %s" % (PATH, error)) from None


def _check(repo, data):
    """The Config of `data`, what a settings file holds. Raises Attention, see load()."""
    _verify(data, _SETTINGS, _OPTIONAL, "")
    for name in ("writers", "advisers"):
        data[name] = [_role(table, "%s[%d]" % (name, number), name == "writers")
                      for number, table in enumerate(data[name], 1)]
    if repo.base is not None and data["base"] != repo.base:
        raise Attention('%s: base is "%s" but the door protects "%s" (git config agent-veto.base)'
                        % (PATH, data["base"], repo.base))
    for name in _OPTIONAL:
        data.setdefault(name, [])
    return Config(**data)


def load(repo):
    """Read the settings of `repo` from the main worktree.

    Returns:
        A Config.

    Raises:
        Attention: there is no file, it is not TOML, a setting is missing, unknown, of the wrong
            kind or holds a key (the message names it), or `base` is not the branch the door
            protects.
    """
    return _check(repo, _read(repo))


def key_variables(settings):
    """The environment variables that hold the keys of the advisers of `settings`."""
    return {row.api_key_env for row in settings.writers + settings.advisers if row.api_key_env}


def named_key_variables(repo):
    """The api_key_env names in the settings file of `repo`; see key_names()."""
    return key_names(repo.root)


def key_names(root):
    """Every name that the settings file below `root` gives for api_key_env, also in a file that load()
    refuses: wherever it stands in the TOML, and in a file that is not TOML on any line that looks like it.
    None when there is no file to read. For keeping keys from programs that have no business with them."""
    try:
        text = (root / PATH).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return set()
    try:
        return set(_names_in(tomllib.loads(text)))
    except tomllib.TOMLDecodeError:
        return set(_NAMES_A_KEY.findall(text))


def _names_in(value):
    """The text of every api_key_env in `value`, which tomllib gave."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "api_key_env" and isinstance(item, str):
                yield item
            else:
                yield from _names_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from _names_in(item)


# --- writing the roles back


def _given(row, name, number):
    """The settings of a row that save_roles() was handed, as the file holds them. A "mode", which
    Agent.to_dict() gives, has to fit the rest, so that nothing of another mode stays behind."""
    where = "%s[%d]" % (name, number)
    if isinstance(row, Agent):
        row = row.to_dict()
    if not isinstance(row, dict):
        raise Attention("%s: %s must be a table" % (PATH, where))
    table = {key: value for key, value in row.items() if key != "mode" and not (key in _ROW and value in (None, ""))}
    mode = row.get("mode")
    if mode and _role(table, where, name == "writers").mode != mode:
        raise Attention("%s: %s has settings of another mode than the one it gives" % (PATH, where))
    return table


def _render(settings):
    """The text of a settings file that holds `settings`, a Config."""
    def value(item):
        return json.dumps(item, ensure_ascii=False).replace("\x7f", "\\u007f")  # TOML takes no raw DEL

    lines = [
        "base = %s  # the branch the door protects" % value(settings.base),
        "setup = %s  # run first in a fresh checkout" % value(settings.setup),
        "test = %s  # the full test, run once for each batch; [] records every entry as untested"
        % value(settings.test),
        "test_minutes = %s" % value(settings.test_minutes),
        "language = %s  # advice is written in this" % value(settings.language),
        "secrets_ok = %s  # files that may hold fake keys" % value(settings.secrets_ok),
        "generated = %s  # skipped in code advice" % value(settings.generated),
    ]
    for name, comment in (("writers", "Who writes code. The lead uses the first one."),
                          ("advisers", "Who gives advice, in order: the next one only when the one before cannot.")):
        lines += ["", "# " + comment]
        for row in getattr(settings, name):
            lines.append("[[%s]]" % name)
            lines += ["%s = %s" % (key, value(item)) for key, item in row.to_dict().items() if key != "mode" and item]
            lines.append("")
        lines.pop()
    return "\n".join(lines) + "\n"


def save_roles(repo, *, writers, advisers, language=None):
    """Write new [[writers]], [[advisers]] and, if given, language into the settings of `repo`. Every
    other setting stays as the file has it; comments are not kept.

    Args:
        writers, advisers: lists of rows, each a dict with the settings of one table (as
            Agent.to_dict() gives them) or an Agent.
        language: None keeps the one in the file.

    Returns:
        The Config as the new file is read.

    Raises:
        Attention: there is no file whose other settings could be kept, it cannot be read, or the
            new rows or language are not right. Nothing was written then.
    """
    data = _read(repo)
    for name, rows in (("writers", writers), ("advisers", advisers)):
        if not isinstance(rows, list) or not rows:
            raise Attention("%s: %s must be one or more rows" % (PATH, name))
        data[name] = [_given(row, name, number) for number, row in enumerate(rows, 1)]
    if language is not None:
        if not _text(language) or _control(language) or leaks.has_secret_text(language):
            raise Attention("%s: language must be the name of a language" % PATH)
        data["language"] = language
    settings = _check(repo, data)
    text = _render(settings)
    if _check(repo, tomllib.loads(text)) != settings:  # never put a file in place that reads otherwise
        raise Unforeseen("the settings file that veto wrote does not read back as it was given")
    try:
        path = Path(os.path.realpath(repo.root / PATH))  # through a symbolic link, keeping its mode
        replace_file(path, text.encode(), path.stat().st_mode & 0o7777)
    except OSError as error:
        raise Attention("%s cannot be written: %s" % (PATH, error)) from None
    return load(repo)


def _regex(pattern):
    anchored = "/" in pattern
    translated = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    parts = re.split(r"(\*\*/|\*\*|\*|\?)", pattern.removeprefix("/"))
    body = "".join(translated.get(part, re.escape(part)) for part in parts)
    return body if anchored else "(?:.*/)?" + body


def matches(path, patterns):
    """True if the file `path` (relative to the repository root, with "/") fits any pattern.

    A pattern without "/" fits the file name in any folder ("*.lock"). One with "/" is read from
    the root ("dist/**"). "*" and "?" stay within one name, "**" crosses folders, and every other
    character stands for itself.
    """
    return any(re.fullmatch(_regex(pattern), path, re.DOTALL) for pattern in patterns)
