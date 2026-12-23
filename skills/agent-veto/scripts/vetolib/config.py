"""The settings in .shared_agent/config.toml (handbook appendix A), and its path patterns."""

import re
import sys
import tomllib
from dataclasses import dataclass

from vetolib.repo import Attention

PATH = ".shared_agent/config.toml"
AGENTS = ("claude", "codex")


@dataclass(frozen=True)
class Agent:
    """One entry of `writers` or `advisers`."""

    agent: str
    model: str
    effort: str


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
_AGENT_SETTINGS = {
    "agent": (lambda value: value in AGENTS, '"claude" or "codex"'),
    "model": (_text, "a model name"),
    "effort": (_text, "an effort level"),
}


def _verify(table, settings, optional, where):
    for name in table:
        if name not in settings:
            raise Attention("%s: unknown setting %s%s" % (PATH, where, name))
    for name, (fits, wanted) in settings.items():
        if name not in table:
            if name not in optional:
                raise Attention("%s: %s%s is missing" % (PATH, where, name))
        elif not fits(table[name]):
            raise Attention("%s: %s%s must be %s, not %r" % (PATH, where, name, wanted, table[name]))


def load(repo):
    """Read the settings of `repo` from the main worktree.

    Returns:
        A Config.

    Raises:
        Attention: there is no file, it is not TOML, a setting is missing, unknown or of the
            wrong kind (the message names it), or `base` is not the branch the door protects.
    """
    try:
        data = tomllib.loads((repo.root / PATH).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Attention("there is no %s. Run: veto init" % PATH) from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise Attention("%s cannot be read: %s" % (PATH, error)) from None
    _verify(data, _SETTINGS, _OPTIONAL, "")
    for name in ("writers", "advisers"):
        for number, table in enumerate(data[name], 1):
            _verify(table, _AGENT_SETTINGS, (), "%s[%d]." % (name, number))
        data[name] = [Agent(**table) for table in data[name]]
    if repo.base is not None and data["base"] != repo.base:
        raise Attention('%s: base is "%s" but the door protects "%s" (git config agent-veto.base)'
                        % (PATH, data["base"], repo.base))
    for name in _OPTIONAL:
        data.setdefault(name, [])
    return Config(**data)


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
