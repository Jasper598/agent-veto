"""Passwords and keys in what a branch adds (handbook 4.1). Looks at every commit, merges too.

config.py asks has_secret_text() the same about the values that the owner writes into the settings.
"""

import re
from typing import NamedTuple

from vetolib import config, osutil

_PATTERNS = [(kind, re.compile(pattern)) for kind, pattern in (
    ("private key", rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"),
    ("AWS key", rb"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])"),
    ("AWS key", rb"(?i:aws_?secret_?access_?key)[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+])"),
    ("AWS key", rb"(?<![A-Za-z0-9])ABSK[A-Za-z0-9+/]{100,}"),
    ("GitHub token", rb"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{36,}"),
    ("GitHub token", rb"(?<![A-Za-z0-9])ghs_[0-9]+_eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),
    ("GitHub token", rb"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{60,}"),
    ("Google key", rb"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}"),
    ("Google key", rb"(?<![A-Za-z0-9])AQ\.Ab[0-9A-Za-z_-]{40,}"),
    ("Google key", rb"(?<![A-Za-z0-9])GOCSPX-[0-9A-Za-z_-]{28}"),
    ("Google key", rb"(?<![A-Za-z0-9])ya29\.[0-9A-Za-z_-]{40,}"),
    ("Slack token", rb"(?<![A-Za-z0-9])(?:xox[abeoprs]|xapp)-[0-9]+-[A-Za-z0-9-]{10,}"),
    ("Slack token", rb"(?<![A-Za-z0-9])xoxe\.xox[bp]-[0-9]-[A-Za-z0-9-]{20,}"),
    ("Slack token", rb"hooks\.slack\.com/(?:services|triggers)/[A-Za-z0-9/_+-]{30,}"),
    ("Anthropic key", rb"(?<![A-Za-z0-9])sk-ant-[A-Za-z0-9_-]{32,}"),
    ("OpenAI key", rb"(?<![A-Za-z0-9])sk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{32,}"),
    ("OpenAI key", rb"(?<![A-Za-z0-9])sk-(?:[A-Za-z0-9]{48}(?![A-Za-z0-9])|[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20})"),
    ("OpenRouter key", rb"(?<![A-Za-z0-9])sk-or-v1-[A-Za-z0-9]{32,}"),
    # DeepSeek, Moonshot, DashScope, OpenAI and others. Words joined by "-" or "_", as the names of CSS
    # classes are, are not a key.
    ("API key", rb"(?<![A-Za-z0-9])sk-(?!(?:[a-z]+[0-9]{0,2}[-_])+[a-z]+[0-9]{0,2}(?![A-Za-z0-9_-]))"
                rb"[A-Za-z0-9_-]{20,}"),
    # A variable or a placeholder in the place of the password is none.
    ("password in a URL", rb"https?://[^/\s:@\"'<>?#]+:(?![$*]|%[sdr(])[^/\s@\"'<>\\`{}|^?#]+@"),
)]

# What only a value of the settings can show: a key in a command or an address. Nothing that stands for one
# ("$KEY", "<key>", "YOUR_KEY") counts.
_PASTED = [(kind, re.compile(pattern)) for kind, pattern in (
    ("Bearer token", r"(?i:\bbearer)\s+(?![A-Z][A-Z0-9_]*(?![A-Za-z0-9._~+/=-]))[A-Za-z0-9._~+/=-]{20,}"),
    ("key given to a name",  # API_KEY=..., not the name of a variable or a path to a file
     r"(?i:api[_-]?key|token|secret|passw(?:or)?d)\s*[=:]\s*[\"']?"
     r"(?![A-Z][A-Z0-9_]*(?![^\s\"'$<>{}|;&()]))(?![/~.])(?!(?i:x{3}|\*{3}|your|dummy|example|placeholder|changeme))"
     r"[^\s\"'$<>{}|;&()]{8,}"),
    ("password in a URL", r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@\"'<>?#]+:(?![$*]|%[sdr(])[^/\s@\"'<>\\`{}|^?#]+@"),
    ("Zhipu key", r"(?<![A-Za-z0-9])[0-9a-f]{32}\.[A-Za-z0-9]{16}(?![A-Za-z0-9])"),
)]
_EXAMPLES = (".env.example", ".env.sample", ".env.template")
_ESCAPES = {b"a": b"\a", b"b": b"\b", b"f": b"\f", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"v": b"\v"}


class Leak(NamedTuple):
    """Something that looks like a secret. It never carries the secret itself.

    commit: full id of the commit that added it. path: the file. line: its number in that
    version of the file, or None when the file name alone gives it away. kind: what it looks like.
    """

    commit: str
    path: str
    line: "int | None"
    kind: str


def _kind_of_line(line):
    return next((kind for kind, pattern in _PATTERNS if pattern.search(line)), None)


def has_secret_text(text):
    """What in `text`, a value that somebody typed, looks like a key or password, or None. The answer
    names only the kind, never the value."""
    kind = _kind_of_line(text.encode("utf-8", "replace"))
    return kind or next((kind for kind, pattern in _PASTED if pattern.search(text)), None)


def blanked(text):
    """`text` with everything that looks like a key or password in it blanked out."""
    data = text.encode("utf-8", "replace")
    for _, pattern in _PATTERNS:
        data = pattern.sub(b"***", data)
    text = data.decode("utf-8", "replace")
    for _, pattern in _PASTED:
        text = pattern.sub("***", text)
    return text


def _kind_of_name(path):
    name = path.rsplit("/", 1)[-1].lower()
    if name == ".env" or name.startswith(".env.") and name not in _EXAMPLES:
        return "environment file"
    if name in ("id_rsa", "id_ed25519") or name.endswith((".pem", ".p12", ".pfx")):
        return "key or certificate file"
    return None


def _shown(path):
    """The path, with anything that looks like a secret in it blanked out."""
    name = osutil.encode(path)
    for _, pattern in _PATTERNS:
        name = pattern.sub(b"***", name)
    return osutil.decode(name)


def _unquote(name):
    """Undo the C-style quoting Git uses for names with tabs, quotes, newlines and the like."""
    if not name.startswith(b'"'):
        return name

    def plain(match):
        code = match[1]
        return bytes([int(code, 8)]) if len(code) == 3 else _ESCAPES.get(code, code)

    return re.sub(rb"\\([0-7]{3}|.)", plain, name[1:-1])


def _file_of(header):
    """The file a "diff --git a/P b/P" or "diff --combined P" line is about."""
    _, form, rest = header.split(b" ", 2)
    if form == b"--git":  # without renames both halves name the same file, so they are equally long
        return osutil.decode(_unquote(rest[:(len(rest) - 1) // 2])[2:])
    return osutil.decode(_unquote(rest))


def _binary_in_merge(repo, commit, parents, path):
    """(line number, kind) of secret lines of a binary file that no parent has.

    Git prints no lines for a binary file in a combined diff, not even with --text.
    """
    def lines(revision):
        name = "%s:%s" % (revision, path)
        if repo.git("cat-file", "-e", name, ok=False).returncode == 0:
            with repo.stream("cat-file", "blob", name) as blob:
                for line in blob:
                    yield line.rstrip(b"\n")

    found = {}
    for number, line in enumerate(lines(commit), 1):
        kind = _kind_of_line(line)
        if kind:
            found.setdefault(line, (number, kind))
    for parent in parents:
        if found:
            for line in lines(parent):
                found.pop(line, None)
    return list(found.values())


def find(repo, old, new, allowed):
    """Look for secrets in every commit that is in `new` and not in `old`.

    A secret that a later commit removed is still found: it stays in the history. In a merge
    commit only what none of its parents had counts.

    Args:
        old, new: commits; usually the base branch and the branch coming in.
        allowed: path patterns (`secrets_ok`) of files that are not looked at.

    Returns:
        A list of Leak, [] when there is nothing.
    """
    found = {}

    def report(path, line, kind):
        found.setdefault((commit, path, line), Leak(commit, _shown(path), line, kind))

    commit, parents, path, in_hunk, columns, number = None, [], None, False, 1, 0
    with repo.stream(
            "-c", "core.quotePath=false", "log", "-p", "-c", "-a", "-U0", "--no-renames", "--no-textconv",
            "--no-ext-diff", "--no-color",
            # The owner's settings must not change what is printed or hide anything.
            "--root", "--no-show-signature", "--src-prefix=a/", "--dst-prefix=b/", "--inter-hunk-context=0",
            "--submodule=short", "--format=%x01%H %P", "%s..%s" % (old, new), "--") as output:
        for line in output:
            line = line.removesuffix(b"\n")
            if line.startswith(b"\x01"):
                commit, *parents = line[1:].decode().split()
                path, in_hunk = None, False
            elif line.startswith(b"diff "):
                path, in_hunk = _file_of(line), False
                if config.matches(path, allowed):
                    path = None
            elif path is None:
                continue
            elif line.startswith(b"@@"):
                in_hunk = True
                columns = len(line) - len(line.lstrip(b"@")) - 1  # one per parent
                number = int(re.search(rb" \+(\d+)", line)[1])
            elif not in_hunk:  # the header of a file; "+++ b/..." here is not an added line
                if line.startswith(b"new file mode ") and _kind_of_name(path):
                    report(path, None, _kind_of_name(path))
                elif line == b"Binary files differ" and len(parents) > 1:
                    for at, kind in _binary_in_merge(repo, commit, parents, path):
                        report(path, at, kind)
            elif not line.startswith(b"\\") and b"-" not in line[:columns]:
                if line[:columns] == b"+" * columns:
                    kind = _kind_of_line(line[columns:])
                    if kind:
                        report(path, number, kind)
                number += 1
    return list(found.values())
