"""The settings in .shared_agent/config.toml (handbook appendix A), and its path patterns.

Each [[writers]] and [[advisers]] table, and the [lead] one, says one way to reach an AI (see Agent). A
key never goes into the file: an "api" row names the environment variable that holds it, and only asking
that AI reads the variable, so load() works where no key is set. [policy] switches the steps of the
workflow (see Policy), and every [[rules]] table is a rule of the project (see Rule). An error about a
table names the table and the setting, never its value: a value may be a key that somebody pasted.
"""

import hashlib
import itertools
import json
import os
import re
import sys
import tomllib
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from vetolib import leaks  # leaks imports this module too, for matches(): neither is used before a call
from vetolib.repo import Attention, Unforeseen
from vetolib.state import replace_file

PATH = ".shared_agent/config.toml"
# The AI tools that veto knows by name, as Orca calls them ("agy" is the command of Antigravity).
TOOLS = ("claude", "codex", "opencode", "opencode2", "antigravity", "agy", "cursor")
LOOPBACK = ("127.0.0.1", "localhost", "::1")  # the only hosts that may be reached without HTTPS
# Changes of these files only need no test, where [policy] skip_tests_for_docs is on (handbook 4.1).
DOCS_GLOBS = ("*.md", "docs/**", "LICENSE", "LICENSE.*", ".gitignore")
SCOPES = ("all", "writers", "advisers")  # whom a rule of the project is told
UNSET = object()  # what save_panel_settings() takes for a lead that is to stay as the file has it


@dataclass(frozen=True)
class Agent:
    """One entry of `writers` or `advisers`, or the `lead`. Its mode says how it is reached: "cli" (a tool
    that veto or Orca knows, by `agent` and `model`), "command" (the owner's own command) or "api" (an
    OpenAI-compatible address). `name` and `role_prompt` say what it is there for. What is not set is ""."""

    agent: str
    model: str
    effort: str = ""
    command: str = ""
    api_base: str = ""
    api_key_env: str = ""
    name: str = ""
    role_prompt: str = ""

    @property
    def mode(self):
        return "api" if self.api_base else "command" if self.command else "cli"

    def to_dict(self):
        return {"mode": self.mode, "name": self.name, "role_prompt": self.role_prompt, "agent": self.agent,
                "model": self.model, "effort": self.effort, "command": self.command, "api_base": self.api_base,
                "api_key_env": self.api_key_env}


Role = Agent  # what [lead] is too


@dataclass(frozen=True)
class Policy:
    """[policy]: the switches of the workflow."""

    skip_tests_for_docs: bool = False
    use_fast_test_on_merge: bool = True
    require_plan_look: bool = True
    require_code_look: bool = True

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class Rule:
    """One [[rules]] table: a rule of the project, told to the writers, the advisers or both (`scope`)."""

    id: str
    text: str
    enabled: bool = True
    scope: str = "all"

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class Config:
    """The settings under their names in the file. Lists are lists; missing optional ones are [], but
    docs_globs are DOCS_GLOBS, policy is Policy() and lead is None."""

    base: str
    test: list
    test_minutes: float
    language: str
    writers: list  # of Agent, at least one
    advisers: list  # of Agent, at least one
    setup: list
    secrets_ok: list
    generated: list
    fast_test: list = field(default_factory=list)
    docs_globs: list = field(default_factory=lambda: list(DOCS_GLOBS))
    lead: "Agent | None" = None
    policy: Policy = Policy()
    rules: list = field(default_factory=list)  # of Rule


def _text(value):
    return isinstance(value, str) and value.strip() != ""


def _texts(value):
    return isinstance(value, list) and all(_text(item) for item in value)


def _minutes(value):
    return type(value) in (int, float) and 0 < value <= sys.float_info.max  # not inf, not nan


def _table(value):
    return isinstance(value, dict)


def _tables(value):
    return isinstance(value, list) and value != [] and all(isinstance(item, dict) for item in value)


def _some_tables(value):
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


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
    "fast_test": (_texts, "a list of commands"),
    "docs_globs": (_texts, "a list of path patterns"),
    "lead": (_table, "a [lead] table"),
    "policy": (_table, "a [policy] table"),
    "rules": (_some_tables, "[[rules]] tables"),
}
_OPTIONAL = ("setup", "secrets_ok", "generated", "fast_test", "docs_globs", "lead", "policy", "rules")
_ROW = {"name": "a short name", "role_prompt": "a text", "agent": "the name of an AI tool", "model": "a model name",
        "effort": "an effort level", "command": "a shell command", "api_base": "an https:// address",
        "api_key_env": "the name of an environment variable"}
_LONGEST = {"name": 80, "role_prompt": 2000}  # characters
_MAY_BREAK = ("command", "role_prompt")  # settings that may hold several lines
_RULE = ("id", "text", "enabled", "scope")
_RULE_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
_RULE_TEXT = 500  # characters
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


def _role(table, where, writer=False):
    """The Agent of one [[writers]], [[advisers]] or [lead] table. `where` names it, like "advisers[2]"."""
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
        if _control(value, "\n\r\t" if name in _MAY_BREAK else "") or name == "name" and ("\u2028" in value
                                                                                       or "\u2029" in value):
            wrong(".%s must not hold control characters" % name)
        if len(value) > _LONGEST.get(name, len(value)):
            wrong(".%s must not be longer than %d characters" % (name, _LONGEST[name]))
        if name == "name" and value.strip().isdigit():
            wrong(".name must not be a number: --writer and --adviser take a number for the place in the list")
        values[name] = value

    agent, model = values["agent"], values["model"]
    command, base, variable = values["command"], values["api_base"], values["api_key_env"]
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
    if writer and base and agent not in ("", "api"):
        wrong('.agent has to be left out, or be "api", for a writer with api_base')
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
    return Agent(agent or ("api" if mode == "api" else "custom"), model, values["effort"], command, base, variable,
                 values["name"], values["role_prompt"])


def _lead(table):
    """The Agent of [lead], or None where nothing is set in it."""
    return None if all(value == "" for value in table.values()) else _role(table, "lead")


def _policy(table):
    """The Policy of [policy]."""
    for name, value in table.items():
        if name not in Policy.__dataclass_fields__:
            raise Attention("%s: unknown setting policy.%s" % (PATH, leaks.blanked(name)))
        if type(value) is not bool:
            raise Attention("%s: policy.%s must be true or false" % (PATH, name))
    return Policy(**table)


def _rules(tables):
    """The Rules of the [[rules]] tables, those without an id numbered "r1", "r2" and so on."""
    rules, taken = [], set()
    for number, table in enumerate(tables, 1):
        where = "rules[%d]" % number

        def wrong(what):
            raise Attention("%s: %s%s" % (PATH, where, what))

        for name in table:
            if name not in _RULE:
                raise Attention("%s: unknown setting %s.%s" % (PATH, where, leaks.blanked(name)))
        ident, text = table.get("id", ""), table.get("text", "")
        enabled, scope = table.get("enabled", True), table.get("scope", "all")
        for name, value in (("id", ident), ("text", text), ("scope", scope)):
            if not isinstance(value, str):
                wrong(".%s must be a text, in quotes" % name)
            kind = leaks.has_secret_text(value)
            if kind:
                wrong(".%s looks like it holds a key or password (%s): %s" % (name, kind, _KEYS))
        if ident and not _RULE_ID.fullmatch(ident):
            wrong(".id must be 1 to 40 letters, digits, '_' or '-'")
        if ident and ident in taken:
            wrong(".id is that of an earlier rule too")
        if not text.strip():
            wrong(".text is missing")
        if _control(text, "\n\r\t"):
            wrong(".text must not hold control characters")
        if len(text) > _RULE_TEXT:
            wrong(".text must not be longer than %d characters" % _RULE_TEXT)
        if type(enabled) is not bool:
            wrong(".enabled must be true or false")
        if scope not in SCOPES:
            wrong(".scope must be %s" % " or ".join('"%s"' % name for name in SCOPES))
        taken.add(ident)
        rules.append((ident, text, enabled, scope))
    free = ("r%d" % number for number in itertools.count(1) if "r%d" % number not in taken)
    return [Rule(ident or next(free), text, enabled, scope) for ident, text, enabled, scope in rules]


def _verify(table, settings, optional, where):
    for name in table:
        if name not in settings:
            raise Attention("%s: unknown setting %s%s" % (PATH, where, leaks.blanked(name)))
    for name, (fits, wanted) in settings.items():
        if name not in table:
            if name not in optional:
                raise Attention("%s: %s%s is missing" % (PATH, where, name))
        elif not fits(table[name]):
            hidden = name in ("writers", "advisers", "lead", "policy", "rules")  # may hold pasted keys
            given = "" if hidden else ", not %s" % leaks.blanked(repr(table[name]))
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
    for name in ("setup", "secrets_ok", "generated", "fast_test", "rules"):
        data.setdefault(name, [])
    data.setdefault("docs_globs", list(DOCS_GLOBS))
    if data["fast_test"] and not data["test"]:
        raise Attention("%s: fast_test requires test (the full test suite for veto release) to be configured as well"
                        % PATH)
    data["lead"] = _lead(data.get("lead", {}))
    data["policy"] = _policy(data.get("policy", {}))
    data["rules"] = _rules(data["rules"])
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


def pick(rows, chosen, kind):
    """(place, row) of the row of `rows` that `chosen`, an option of the command line, names: its number from 1,
    or its name. `kind` is "writer" or "adviser", for messages.

    Raises:
        Attention: there is no such row, or more than one of that name.
    """
    if re.fullmatch(r"[1-9][0-9]*", chosen):
        place = int(chosen) - 1
        if place >= len(rows):
            raise Attention("there is no %s %s: %s names %d" % (kind, chosen, PATH, len(rows)))
        return place, rows[place]
    found = [(place, row) for place, row in enumerate(rows) if chosen and row.name == chosen]
    if len(found) == 1:
        return found[0]
    if found:
        raise Attention('%d %ss are called "%s": give its number instead, %s'
                        % (len(found), kind, leaks.blanked(chosen), " or ".join(str(place + 1) for place, _ in found)))
    raise Attention('there is no %s called "%s" in %s: give its name, or its number from 1 to %d'
                    % (kind, leaks.blanked(chosen), PATH, len(rows)))


def test_sig(settings):
    """A short name for the commands of the full test run: a run of other commands does not count."""
    text = json.dumps({"setup": settings.setup, "test": settings.test})
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def key_variables(settings):
    """The environment variables that hold the keys of the writers, advisers and lead of `settings`."""
    rows = [*settings.writers, *settings.advisers, *([settings.lead] if settings.lead else [])]
    return {row.api_key_env for row in rows if row.api_key_env}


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


# --- writing the settings back


def _given(row, where, writer=False):
    """The settings of a row that save_panel_settings() was handed, as the file holds them; {} where
    nothing is set. A "mode", which Agent.to_dict() gives, has to fit the rest, so that nothing of
    another mode stays behind."""
    if isinstance(row, Agent):
        row = row.to_dict()
    if not isinstance(row, dict):
        raise Attention("%s: %s must be a table" % (PATH, where))
    table = {key: value for key, value in row.items() if key != "mode" and not (key in _ROW and value in (None, ""))}
    mode = row.get("mode")
    if table and mode and _role(table, where, writer).mode != mode:
        raise Attention("%s: %s has settings of another mode than the one it gives" % (PATH, where))
    return table


def _value(item):
    """`item` as TOML, a string that has several lines on several lines."""
    quoted = json.dumps(item, ensure_ascii=False).replace("\x7f", "\\u007f")  # TOML takes no raw DEL
    if not (isinstance(item, str) and "\n" in item):
        return quoted
    # A newline after the opening quotes is not part of the string; the rest is escaped as JSON has it.
    body = re.sub(r"\\(.)", lambda found: "\n" if found[1] == "n" else found[0], quoted[1:-1])
    return '"""\n%s"""' % body


def _lines(row):
    """The lines of one [[writers]], [[advisers]] or [lead] table."""
    return ["%s = %s" % (key, _value(item)) for key, item in row.to_dict().items() if key != "mode" and item]


def _render(settings, data):
    """The text of a settings file that holds `settings`, a Config. `data`, what the file is to say as
    tomllib gives it, decides which of the optional settings are written."""
    lines = [
        "base = %s  # the branch the door protects" % _value(settings.base),
        "setup = %s  # run first in a fresh checkout" % _value(settings.setup),
        "test = %s  # the full test, run once for each batch; [] records every entry as untested"
        % _value(settings.test),
    ]
    if "fast_test" in data:
        lines.append("fast_test = %s  # run for each batch in place of test; veto release still runs test"
                     % _value(settings.fast_test))
    lines += [
        "test_minutes = %s" % _value(settings.test_minutes),
        "language = %s  # advice is written in this" % _value(settings.language),
        "secrets_ok = %s  # files that may hold fake keys" % _value(settings.secrets_ok),
        "generated = %s  # skipped in code advice" % _value(settings.generated),
    ]
    if "docs_globs" in data:
        lines.append("docs_globs = %s  # a change of only these needs no test where [policy] says so"
                     % _value(settings.docs_globs))
    if settings.lead:
        lines += ["", "# Who coordinates the work.", "[lead]", *_lines(settings.lead)]
    for name, comment in (("writers", "Who writes code. The lead uses the first one."),
                          ("advisers", "Who gives advice, in order: the next one only when the one before cannot.")):
        lines += ["", "# " + comment]
        for row in getattr(settings, name):
            lines += ["[[%s]]" % name, *_lines(row), ""]
        lines.pop()
    if "policy" in data:
        lines += ["", "[policy]", *("%s = %s" % (key, _value(item)) for key, item in data["policy"].items())]
    for rule in settings.rules:
        lines += ["", "[[rules]]", *("%s = %s" % (key, _value(item)) for key, item in rule.to_dict().items())]
    return "\n".join(lines) + "\n"


def save_panel_settings(repo, *, writers, advisers, language=None, lead=UNSET, policy=None, rules=None):
    """Write new [[writers]], [[advisers]] and, where given, language, [lead], [policy] and [[rules]] into the
    settings of `repo`. Every other setting stays as the file has it; comments are not kept.

    Args:
        writers, advisers: lists of rows, each a dict with the settings of one table (as
            Agent.to_dict() gives them) or an Agent.
        language: None keeps the one in the file.
        lead: a row like those; None, or one with nothing set, takes [lead] out. UNSET keeps the one there.
        policy: a Policy, or a dict of switches: those not named stay as the file has them. None keeps all.
        rules: the whole list of rules, dicts or Rules. None keeps the ones in the file.

    Returns:
        The Config as the new file is read.

    Raises:
        Attention: there is no file whose other settings could be kept, it cannot be read, or the
            new settings are not right. Nothing was written then.
    """
    data = _read(repo)
    for name, rows in (("writers", writers), ("advisers", advisers)):
        if not isinstance(rows, list) or not rows:
            raise Attention("%s: %s must be one or more rows" % (PATH, name))
        data[name] = [_given(row, "%s[%d]" % (name, number), name == "writers") for number, row in enumerate(rows, 1)]
    if language is not None:
        if not _text(language) or _control(language) or leaks.has_secret_text(language):
            raise Attention("%s: language must be the name of a language" % PATH)
        data["language"] = language
    if lead is not UNSET:
        table = {} if lead is None else _given(lead, "lead")
        if table:
            data["lead"] = table
        else:
            data.pop("lead", None)
    if policy is not None:
        if isinstance(policy, Policy):
            policy = policy.to_dict()
        if not isinstance(policy, dict):
            raise Attention("%s: policy must be a table" % PATH)
        there = data.get("policy")
        data["policy"] = {**(there if isinstance(there, dict) else {}), **policy}
    if rules is not None:
        if not isinstance(rules, list):
            raise Attention("%s: rules must be a list of rules" % PATH)
        data["rules"] = [rule.to_dict() if isinstance(rule, Rule) else rule for rule in rules]
    settings = _check(repo, dict(data))
    text = _render(settings, data)
    if _check(repo, tomllib.loads(text)) != settings:  # never put a file in place that reads otherwise
        raise Unforeseen("the settings file that veto wrote does not read back as it was given")
    try:
        path = Path(os.path.realpath(repo.root / PATH))  # through a symbolic link, keeping its mode
        replace_file(path, text.encode(), path.stat().st_mode & 0o7777)
    except OSError as error:
        raise Attention("%s cannot be written: %s" % (PATH, error)) from None
    return load(repo)


def save_roles(repo, *, writers, advisers, language=None):
    """save_panel_settings() of the roles and the language alone."""
    return save_panel_settings(repo, writers=writers, advisers=advisers, language=language)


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
