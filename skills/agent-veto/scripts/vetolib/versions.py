"""What the record and the repository say about versions (handbook 4.3, 4.4, 4.7).

Read-only queries that the commands share: nothing here writes or prints. `record` is what
State.entries() gives, and "last" means the place in it, not the time written there: a computer's
clock can be set back.

A version has its plan in .shared_agent/plans/<version>.md and its advice in
.shared_agent/looks/<version>/, both in the main worktree, and its tag is its name.
"""

import codecs
import re
from pathlib import Path
from typing import NamedTuple

from vetolib.repo import Attention

PLANS = ".shared_agent/plans"
LOOKS = ".shared_agent/looks"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
LONGEST_NAME = 120  # characters: a tag is a file name too
# What follows "plan", "code" or "code-<feature>" in the name of a file of one round of advice.
_ROUND = r"-([1-9][0-9]*)(?:\.md|\.task\.md|\.md\.part)"


def _written_at(path):
    """When the file `path` was last written (seconds since 1970), if it holds more than white space;
    None if it does not, is not there or cannot be read."""
    try:
        if not path.read_bytes().removeprefix(codecs.BOM_UTF8).strip():
            return None
        return path.stat().st_mtime
    except OSError:
        return None


# --- names, plans and tags


def valid_name(repo, version):
    """True if `version` can name a version: an ASCII letter or digit, then ASCII letters, digits,
    ".", "_", "-" and "+", at most LONGEST_NAME characters, and a name that Git accepts for a tag."""
    return (len(version) <= LONGEST_NAME and _NAME.fullmatch(version) is not None
            and repo.git("check-ref-format", "refs/tags/" + version, ok=False).returncode == 0)


def require_name(repo, version):
    """`version`, if it can name a version (valid_name). Raises Attention otherwise."""
    if len(version) > LONGEST_NAME:  # before anything is looked at under that name
        raise Attention("version name is too long (at most %d characters)" % LONGEST_NAME)
    if not valid_name(repo, version):
        raise Attention('"%s" cannot name a version. The name is the tag and the name of the plan: ASCII '
                        "letters, digits, '.', '_', '-' and '+', starting with a letter or a digit, and one "
                        "that Git accepts for a tag." % version)
    return version


def plan(repo, version):
    """The whole text of the plan of `version`.

    Raises:
        Attention: the name cannot name a version, or there is no plan, it cannot be read, or nothing
            is in it.
    """
    where = "%s/%s.md" % (PLANS, require_name(repo, version))
    try:
        text = (repo.root / where).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise Attention("there is no plan for %s. Write %s first." % (version, where)) from None
    except (OSError, UnicodeDecodeError) as error:
        raise Attention("the plan %s cannot be read: %s" % (where, error)) from None
    if not text.strip():
        raise Attention("the plan %s is empty. Write in it what the version is to do." % where)
    return text


def tagged(repo, version):
    """The commit that the tag `version` marks, annotated or not, or None if there is no such tag."""
    return repo.rev("refs/tags/" + version) if valid_name(repo, version) else None


def new_plans(repo, record):
    """The versions that have a plan and were never started or tagged, the oldest plan first.

    A file in the plans folder counts if it is "<a version name>.md" and something is in it. Plans
    of the same age come in the order of their names.
    """
    started = {entry.get("version") for entry in record if entry.get("kind") == "start"}
    found = []
    for path in (repo.root / PLANS).glob("*.md"):
        version, written = path.name[:-len(".md")], _written_at(path)
        if written is not None and version not in started and valid_name(repo, version) \
                and not tagged(repo, version):
            found.append((written, version))
    return [version for _, version in sorted(found)]


# --- the open version and its release


def last_start(record):
    """The "start" entry of the open version, or None.

    The open version is that of the last "start" entry, unless it has a "release" entry after that
    one. A version started earlier was replaced by it and does not come back.
    """
    released = set()
    for entry in reversed(record):
        if entry.get("kind") == "release":
            released.add(entry.get("version"))
        elif entry.get("kind") == "start":
            return None if entry.get("version") in released else entry
    return None


def open_version(record):
    """The name of the open version (see last_start), or None."""
    start = last_start(record)
    return start["version"] if start else None


def last_preview(record):
    """The last "preview" entry for the open version since it was started: what veto release showed
    the owner. None if there is none, or no version is open."""
    version = open_version(record)
    if version is None:
        return None
    for entry in reversed(record):
        if entry.get("kind") == "start":
            return None
        if entry.get("kind") == "preview" and entry.get("version") == version:
            return entry
    return None


def pending_release_tag(repo, record):
    """The last "release" entry if its tag is missing and no version was started since, else None.

    veto release writes the entry before it makes the tag, so this is one that a cut or a failed
    signing left half done.
    """
    for entry in reversed(record):
        if entry.get("kind") == "start":
            return None
        if entry.get("kind") == "release":
            return None if tagged(repo, entry["version"]) else entry
    return None


# --- what came in since the last version


def since(repo, record):
    """Where the last version ended: (its name, its commit), or (None, where veto was installed).

    That is the nearest tag in the history of the main branch that has a plan of the same name; other
    tags, as deployments make them, do not count. Nearest means with the fewest commits after it.
    Without one, it is the "main" of the first "init" entry of the record, never just the first
    commit of the repository.

    Raises:
        Attention: there is no such tag and no "init" entry.
    """
    main = "refs/heads/" + repo.base
    listed = repo.git("for-each-ref", "--merged=" + main, "--format=%(refname)", "refs/tags")
    found = []
    for ref in listed.split("\n"):
        name = ref.removeprefix("refs/tags/")
        if len(name) <= LONGEST_NAME and _NAME.fullmatch(name) and (repo.root / PLANS / (name + ".md")).is_file():
            commit = tagged(repo, name)
            if commit:
                found.append((int(repo.git("rev-list", "--count", "%s..%s" % (commit, main))), name, commit))
    if found:
        _, name, commit = min(found)
        return name, commit
    installed = next((entry["main"] for entry in record if entry.get("kind") == "init"), None)
    if installed is None:
        raise Attention("there is no record of where %s stood when veto was installed, so veto cannot tell "
                        "what is new. Run: veto init" % repo.base)
    return None, installed


def came_in(repo, record, old, new):
    """What came in on the main branch after `old` up to `new`: the commits that `git log
    --first-parent` gives, the oldest first.

    Returns:
        A list of dicts with "commit" (full id), "title", "raw_title" (the subject line as it is) and
        "branch". A subject that ends in " (<name>)", where an "in" entry of the record lists <name>
        among its branches, is that of a branch that came in: "branch" is <name> and "title" is the
        subject without it. Otherwise "branch" is None and "title" is the subject.
    """
    entered = {branch for entry in record if entry.get("kind") == "in" for branch in entry.get("branches") or ()}
    listed = repo.git("log", "--first-parent", "--reverse", "--no-show-signature", "--format=%H%x00%s",
                      "%s..%s" % (old, new))
    found = []
    for line in filter(None, listed.split("\n")):
        commit, subject = line.split("\0", 1)
        title, branch = subject, None
        opening = subject.rfind(" (")  # a branch name has no space in it, so it would begin here
        if opening >= 0 and subject.endswith(")") and subject[opening + 2:-1] in entered:
            title, branch = subject[:opening], subject[opening + 2:-1]
        found.append({"commit": commit, "title": title, "raw_title": subject, "branch": branch})
    return found


def untested(repo, record, since_commit):
    """The "in" entries, oldest first, that brought something into the main branch after
    `since_commit` without a test run: their "main" is in `since_commit`..main and "tested" is not
    true."""
    newer = set(repo.git("rev-list", "%s..refs/heads/%s" % (since_commit, repo.base)).split("\n"))
    return [entry for entry in record
            if entry.get("kind") == "in" and entry.get("tested") is not True and entry.get("main") in newer]


def tier_of(entry):
    """What was run on the commit of an "in" or "preview" entry: "full", "fast", "docs" (documentation
    only, so nothing) or "none". An older veto did not say: what it tested passed the full test."""
    return entry.get("test_tier") or ("full" if entry.get("tested") is True else "none")


def tested_at(record, main_commit, sig=None):
    """When exactly `main_commit` first passed the full test, as the record has it, or None if it never did.
    With `sig`, config.test_sig() of the commands now, a full test of other commands does not count; an
    entry of an older veto, which did not note the commands, does.

    An "in" entry of it that passed gives its "at". A "preview" entry that did may have taken over an
    earlier result, so it gives its "tested_at", or its "at" without one.
    """
    for entry in record:
        if entry.get("main") == main_commit and entry.get("tested") is True and tier_of(entry) == "full" \
                and (sig is None or "test_tier" not in entry or entry.get("test_sig") == sig):
            if entry.get("kind") == "in":
                return entry["at"]
            if entry.get("kind") == "preview":
                return entry.get("tested_at") or entry["at"]
    return None


# --- advice


def looks_of(record, what, version):
    """Every "look" entry for `what` ("plan" or "code") of `version`, the oldest first."""
    return [entry for entry in record
            if entry.get("kind") == "look" and entry.get("what") == what and entry.get("version") == version]


def last_look(record, what, version):
    """The last of looks_of(), which says whether the advice is all there, or None."""
    found = looks_of(record, what, version)
    return found[-1] if found else None


def part_answered(repo, part):
    """True if `part`, one of the "parts" of a "look" entry, is answered: its "answer_file" (from the
    main worktree) is there with something in it. A .task.md or .part file is no answer."""
    name = part.get("answer_file")
    return (bool(name) and name.endswith(".md") and not name.endswith(".task.md")
            and _written_at(repo.root / name) is not None)


def unanswered(repo, look):
    """The parts of the "look" entry `look` that are not answered yet."""
    return [part for part in look["parts"] if not part_answered(repo, part)]


def look_numbers(repo, version, name):
    """The numbers <N> of the files <name>-<N>.md, .task.md and .md.part in looks/<version>/, a set.

    `name` is "plan", "code" or "code-<feature>". Other files, such as plan-picks.md, do not count. A
    new round of advice takes max(numbers, default=0) + 1.
    """
    folder = repo.root / LOOKS / version
    if not folder.is_dir():
        return set()
    pattern = re.compile(re.escape(name) + _ROUND)
    return {int(found[1]) for path in folder.iterdir() if (found := pattern.fullmatch(path.name))}


class PlanLook(NamedTuple):
    """The latest round of advice on a plan.

    number: the <N> in plan-<N>. path: its answer file, looks/<version>/plan-<N>.md in the main
    worktree. mtime: when that was written (seconds since 1970), None while it is not answered.
    """

    number: int
    path: Path
    mtime: "float | None"

    @property
    def answered(self):
        """True once the answer file is there with something in it."""
        return self.mtime is not None


def latest_plan_look(repo, record, version):
    """The latest round of advice on the plan of `version` (handbook 4.4), or None if there is none.

    A round is a number <N>, taken from the last "look" entry and from the files plan-<N>.md,
    .task.md and .md.part in looks/<version>/; the largest is the latest. It is answered only if its
    own plan-<N>.md is there with something in it: an earlier answer does not stand in for it. Advice
    that was saved there by hand counts the same way.
    """
    numbers = look_numbers(repo, version, "plan")
    asked = last_look(record, "plan", version)
    if asked:
        pattern = re.compile("plan" + _ROUND)
        for part in asked["parts"]:
            for name in (part.get("task_file"), part.get("answer_file")):
                found = pattern.fullmatch(Path(name).name) if name else None
                if found:
                    numbers.add(int(found[1]))
    if not numbers:
        return None
    number = max(numbers)
    path = repo.root / LOOKS / version / ("plan-%d.md" % number)
    return PlanLook(number, path, _written_at(path))
