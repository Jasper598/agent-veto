"""The lock on the base branch: the hook, its self-test, and where the branch stands (handbook 4.5)."""

import os
import re
import time
from pathlib import Path

from vetolib import osutil
from vetolib.repo import Attention, Unforeseen
from vetolib.state import State, replace_file

HOOK_NAME = "reference-transaction"
HOOK_SOURCE = Path(__file__).resolve().parents[2] / "hooks" / HOOK_NAME
# Read now: `veto merge` may be updating veto itself while it runs. With LF endings only, even where Git checked
# veto out with CRLF: sh would not run that.
HOOK = HOOK_SOURCE.read_bytes().replace(b"\r\n", b"\n")
LOCK_PAUSES = (0, 0.02, 0.05, 0.1, 0.3)  # seconds before each try of the self-test


class Outside(Attention):
    """The base branch changed without going through veto.

    Attributes:
        was: the commit the record says it stood at.
        now: the commit it points to now, or None if the branch is gone.
        commits: (id, title) of the commits on it now that were not on `was`, oldest first.
        forward: True if it only moved ahead. This is the one case the owner can claim with
            `veto allow`; anything else has to be put back.
        facts: the message without asking for anything, for when veto allow cannot be run.
    """

    def __init__(self, message, was, now, commits=(), forward=False, facts=None):
        super().__init__(message)
        self.was, self.now, self.commits, self.forward = was, now, list(commits), forward
        self.facts = facts or message


def hook_places(repo):
    """Where the hook file belongs: one path per distinct hooks folder of all present worktrees.

    With the default hooks folder that is a single path. With a relative core.hooksPath each
    worktree has its own; folders that are one and the same under two names count once, under
    the first. veto's own temporary checkouts are left out.
    """
    worktrees = repo.worktrees()
    # Read after listing: a checkout that another veto made in between is on record by now.
    ours = set(map(osutil.path_key, State(repo).checkout_paths()))
    places = {}  # by the folder that is really written to
    for worktree in worktrees:
        if not worktree.exists or osutil.path_key(worktree.path) in ours:
            continue
        try:
            folder = repo.git("rev-parse", "--git-path", "hooks", cwd=worktree.path)
        except (OSError, Attention):
            if worktree.exists:
                raise
        if not worktree.exists:  # removed since it was listed, perhaps while we asked
            continue
        place = Path(os.path.normpath(worktree.path / folder)) / HOOK_NAME
        places.setdefault(osutil.path_key(place.parent), place)
    return list(places.values())


def can_write(repo, path):
    """True if veto may create or replace the file `path` itself.

    That is: it is inside the common Git directory, or inside a worktree and not under version
    control there. Anything else is for the owner to do.
    """
    real = Path(os.path.realpath(Path(path).parent)) / Path(path).name
    if real.is_relative_to(repo.common):
        return True
    inside = [w for w in repo.worktrees() if w.exists and real.is_relative_to(os.path.realpath(w.path))]
    if not inside:
        return False
    worktree = max(inside, key=lambda w: len(w.path.parts))  # worktrees may sit inside one another
    relative = real.relative_to(os.path.realpath(worktree.path))
    if os.path.normcase(relative.parts[0]) == ".git":
        return False
    if repo.ignorecase:  # a tracked "Hooks/Reference-Transaction" is this very file there
        return not repo.git("ls-files", "--", ":(icase,literal)" + relative.as_posix(), cwd=worktree.path)
    return not repo.git("--literal-pathspecs", "ls-files", "--", relative.as_posix(), cwd=worktree.path)


def spelled(place):
    """The name of the file `place` as its folder has it: on a file system that takes no note of case, the file
    that Git runs as reference-transaction may be called "Reference-Transaction". place.name if there is none."""
    try:
        there = os.lstat(place)
        names = os.listdir(place.parent)
    except OSError:
        return place.name
    if place.name in names:
        return place.name
    for name in names:
        if osutil.fold(name) == osutil.fold(place.name) and os.path.samestat(there, os.lstat(place.parent / name)):
            return name
    return place.name


def executable(place):
    """True if Git can run the file `place`. Windows has no such permission: it runs a hook by its first line."""
    return osutil.WINDOWS or os.access(place, os.X_OK)


def _in_order(place):
    try:
        return place.read_bytes() == HOOK and executable(place)
    except OSError:
        return False


def is_ours(place):
    """True if the file `place` is veto's hook: as it is now, older, or changed.

    The one sign is a line starting with "# agent-veto:", which later versions have to keep.
    Anything without it is somebody else's, also an empty file, and so is one that cannot be read.
    """
    try:
        content = place.read_bytes()
    except OSError:
        return False
    return re.search(rb"(?m)^# agent-veto:", content) is not None


def install_hook(place):
    """Write veto's hook to the file `place`, executable, replacing what is there.

    It asks nothing: see can_write() and is_ours() first.
    """
    replace_file(place, HOOK, 0o755)


def check(repo, state, written=None):
    """Make sure every worktree has the hook, restoring it where veto may.

    A hook that is missing, not executable, or one of ours (is_ours) that differs from the
    current one is written anew.

    Args:
        written: a list that gets each path as it is written, for a caller that has to say so even
            when a later place makes this fail.

    Returns:
        The paths that were written.

    Raises:
        Attention: veto is not installed, or a place holds somebody else's hook or one that
            veto may not write; the message names it.
    """
    if repo.base is None:
        raise Attention("veto is not installed in this repository. Run: veto init")
    written = [] if written is None else written
    for place in hook_places(repo):
        if _in_order(place):
            continue
        if not can_write(repo, place):
            raise Attention(
                "the door is not locked: the hook at %s is missing or not as it should be, and veto "
                "does not write there (outside the repository or under version control). The owner "
                "has to copy %s there%s." % (place, HOOK_SOURCE, "" if osutil.WINDOWS else " and make it executable"))
        if os.path.lexists(place) and not is_ours(place):
            raise Attention(
                "the door is not locked: %s is a hook that is not veto's. Run veto init --yes, which "
                "keeps it and calls it first." % place)
        install_hook(place)
        written.append(place)
    return written


def probe(repo, worktree=None):
    """Try to move the base branch without an approval and give up before it could move.

    Args:
        worktree: the worktree to try from; the main one by default.

    Returns:
        True only if the hook refused it, saying "agent-veto:". False means the door is open.
        Always leaves the same three small unreferenced objects for one position of the branch.

    Raises:
        Attention: there is no base branch, or it stayed locked by another Git process, so the
            hook was never asked.
    """
    if repo.base is None:
        return False
    cwd = worktree or repo.root
    names = [repo.base]
    if repo.ignorecase and not repo.base.isascii() and repo.base.swapcase() != repo.base:
        names.append(repo.base.swapcase())  # the same branch there, which the hook has to know
    tip = repo.branch_tip(repo.base)
    if tip is None:
        raise Attention("the self-test could not run: there is no branch %s" % repo.base)
    who = {}
    for role in ("AUTHOR", "COMMITTER"):
        who["GIT_%s_NAME" % role] = "agent-veto"
        who["GIT_%s_EMAIL" % role] = "probe@agent-veto.invalid"
        who["GIT_%s_DATE" % role] = "2000-01-01T00:00:00Z"
    blob = repo.git("hash-object", "-w", "--stdin", input="probe\n", cwd=cwd)
    tree = repo.git("mktree", input="100644 blob %s\tagent-veto-probe\n" % blob, cwd=cwd)
    commit = repo.git("commit-tree", "--no-gpg-sign", tree, "-p", tip, "-m", "probe", env=who, cwd=cwd)
    return all(_refused(repo, cwd, "refs/heads/" + name, commit) for name in names)


def _refused(repo, cwd, ref, commit):
    """True if the hook refuses to move `ref` to `commit`; nothing is moved either way."""
    for pause in LOCK_PAUSES:  # a merge that is moving the branch holds it for a moment
        time.sleep(pause)
        done = repo.git("update-ref", "--stdin", cwd=cwd, ok=False,
                        input="start\nupdate %s %s\nprepare\nabort\n" % (ref, commit))
        if done.returncode != 0 and "agent-veto:" in done.stdout + done.stderr:
            return True
        if "cannot lock ref" not in done.stderr:
            return False
    raise Attention("the self-test could not run, because Git cannot lock %s. Run the command again; if no "
                    "other command is running, delete the lock file that Git names:\n%s"
                    % (repo.base, done.stderr.strip()))


def _remote_has(repo, commit):
    """The same rule as in the hook: agent-veto.trustRemote already has the commit."""
    remote = repo.git("config", "--get", "agent-veto.trustRemote", ok=False).stdout.rstrip("\n")
    if not remote.startswith("refs/remotes/") or remote == "refs/remotes/":
        return False
    return repo.git("merge-base", "--is-ancestor", commit, remote, ok=False).returncode == 0


def _listing(repo, old, new):
    """(id, title) of the commits reachable from `new` but not from `old`, oldest first."""
    out = repo.git("log", "--reverse", "--no-show-signature", "--format=%H%x00%s", "%s..%s" % (old, new))
    return [tuple(line.split("\0", 1)) for line in out.split("\n") if line]


def _lines(commits):
    return "".join("\n  %s %s" % (commit[:12], title) for commit, title in commits)


def settle(repo, state):
    """Compare where the base branch stands with where the record says it stood.

    Call only while holding state.lock(): otherwise a move that is under way looks like a
    finished one. Call check() first; this does not look at the hook.

    The record is the last "init" or "in" entry, so whoever appends an "init" entry where veto is
    installed already must settle() first, or a change from outside is silently accepted.

    Returns:
        None if it has not moved. If it moved forward with an approval (a power cut came before
        the record) or to a commit the trusted remote has, the "in" entry now added for it.

    Raises:
        Outside: any other change, including a symbolic ref or a deleted branch.
        Attention: veto is not installed, or there is no record of where the branch stood.
    """
    if repo.base is None:
        raise Attention("veto is not installed in this repository. Run: veto init")
    base = repo.base
    was = next((e["main"] for e in reversed(state.entries()) if e.get("kind") in ("init", "in")), None)
    if was is None:
        raise Attention("there is no record of where %s stood. Run: veto init" % base)
    ref = "refs/heads/%s" % base
    target = repo.git("symbolic-ref", "-q", ref, ok=False)
    now = repo.branch_tip(base)
    if target.returncode == 0:
        raise Outside(
            "%s became a symbolic ref to %s outside the door: it stood at %s and now reads %s. It has "
            "to be an ordinary branch at %s again." % (base, target.stdout.strip(), was, now, was), was, now)
    if now == was:
        return None
    if now is None:
        raise Outside("%s is gone: it stood at %s and now points nowhere. It has to be put back there."
                      % (base, was), was, None)
    known = repo.rev(was) is not None  # a rewritten commit may be long gone
    if known and repo.is_ancestor(was, now):
        approval = state.approval(was, now)
        if approval is not None:
            ran = {name: approval[name] for name in ("test_tier", "test_sig") if name in approval}
            return state.append("in", main=now, branches=approval.get("branches", []),
                                tested=approval.get("tested", False), owner=approval.get("owner"),
                                answer=approval.get("answer"), outside=approval.get("outside", False),
                                healed=True, **ran)
        if _remote_has(repo, now):
            return state.append("in", main=now, branches=[], tested=False, owner=None, answer=None,
                                outside=True, healed=True, test_tier="none", test_sig=None)
        commits = _listing(repo, was, now)
        facts = "%s moved outside the door, from %s to %s:%s" % (base, was, now, _lines(commits))
        raise Outside(
            "%s\nAsk the owner: claim these commits with veto allow --outside, or move %s back to %s."
            % (facts, base, was), was, now, commits, forward=True, facts=facts)
    commits = _listing(repo, was, now) if known else []
    lost = _listing(repo, now, was) if known else []
    raise Outside(
        "%s was rewound or rewritten outside the door, from %s to %s.\nNo longer on it:%s\nNew on it:%s\n"
        "The owner has to move %s back to %s." % (base, was, now, _lines(lost) or " (unknown)",
                                                   _lines(commits) or " (nothing)", base, was),
        was, now, commits)


def land(repo, state, old, new, branches, tested, owner=None, answer=None, outside=False, move=None, tier=None,
         sig=None):
    """Let `new` into the base branch: write the approval, move the branch, record it.

    Call only while holding state.lock(), after settle(). Wherever it is cut off, running again
    works: settle() records a move that was made, and an unused approval does no harm.

    Args:
        old, new: full commit ids; the branch stands at `old`.
        branches: names of the branches that come in with it.
        tested: True only if the tests passed on exactly `new`.
        owner: the owner's words, or None.
        answer: the id of the owner's answer, or None.
        outside: True for commits that were on the branch already, which the owner claims.
        move: how to move the branch, called as move(old, new); repo.fast_forward by default.
            Pass another for the owner's uncommitted work, or `lambda old, new: None` when the
            branch is already at `new`.
        tier: what was run on exactly `new`: "full", "fast", "docs" (documentation only, nothing) or
            "none". None records no such thing.
        sig: config.test_sig() of the commands, where tier is "full".

    Returns:
        The "in" entry that was added.

    Raises:
        Attention: from `move`, when Git refuses; nothing is recorded then.
        Unforeseen: `move` returned but the branch is neither at `new` nor ahead of it; nothing is
            recorded then. A branch that is ahead did get `new`: it is recorded, and the next
            settle() reports what came after.
    """
    info = {"branches": list(branches), "tested": tested, "owner": owner, "answer": answer,
            "outside": outside}
    if tier is not None:
        info.update(test_tier=tier, test_sig=sig)
    state.approve(old, new, **info)
    (move or repo.fast_forward)(old, new)
    now = repo.branch_tip(repo.base)
    if now is None or not repo.is_ancestor(new, now):
        raise Unforeseen("Git reported success, but %s is at %s, which does not hold %s" % (repo.base, now, new))
    return state.append("in", main=new, healed=False, **info)
