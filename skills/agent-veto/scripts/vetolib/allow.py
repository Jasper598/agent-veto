"""veto allow (handbook 4.2): let in one thing on the owner's word, without a test run."""

import sys

from vetolib import config, door, leaks, owner
from vetolib.repo import Attention
from vetolib.state import State


def run(repo, args):
    state = State(repo)
    allowed = config.load(repo).secrets_ok
    with state.lock():
        answer = owner.read(args, repo.root)
        owner.show(answer)
        try:
            door.settle(repo, state)
        except door.Outside as outside:
            return _claim(repo, state, args.branch, answer, outside, allowed)
        if args.branch is None:
            return _own_work(repo, state, answer, allowed)
        return _branch(repo, state, args.branch, answer, allowed)


def _warn_about_secrets(repo, old, new, allowed):
    """The owner's word is enough to let them in, but not to keep quiet about them."""
    for leak in leaks.find(repo, old, new, allowed):
        print("veto: warning: %s%s in commit %s looks like it holds a secret (%s). It is let in all the "
              "same; if it is real, replace it." % (leak.path, ":%d" % leak.line if leak.line else "",
                                                    leak.commit[:12], leak.kind), file=sys.stderr)


def _land(repo, state, old, new, branches, answer, **options):
    """door.land() on the owner's word, then say what came in."""
    try:
        door.land(repo, state, old, new, branches, False, answer.words, answer.id, **options)
    except Attention as refused:
        raise Attention("%s was not moved:\n%s\nSee to what is named there, then run the same command again."
                        % (repo.base, refused)) from None
    print("Let in on the owner's word, without a test run:")
    for line in repo.git("log", "--reverse", "--no-show-signature", "--format=%h %s",
                         "%s..%s" % (old, new)).split("\n"):
        print("  " + line)


def _claim(repo, state, branch, answer, outside, allowed):
    """Commits that are on the base branch already, without having come through the door."""
    if not outside.forward:
        raise outside
    if branch is not None:
        raise Attention("%s\nThese commits need the owner's word on their own, before anything else: ask "
                        "about them first, run veto allow without a branch, and then ask about %s."
                        % (outside, branch))
    owner.require_unused(state, answer)
    _warn_about_secrets(repo, outside.was, outside.now, allowed)
    _land(repo, state, outside.was, outside.now, [], answer, outside=True, move=lambda old, new: None)
    print("They were on %s already and are now claimed as the owner's. Nothing else was let in." % repo.base)
    return 0


def _just_let_in(state, answer):
    """The last thing that came in, if it was the owner's own work and came by this very answer.

    That is how a command that was cut off after moving the branch finds its work done. Without an
    id, the same words are all there is to go by.
    """
    last = next((e for e in reversed(state.entries()) if e.get("kind") == "in"), None)
    if last and last["branches"] == [] and last["answer"] == answer.id and last["owner"] == answer.words:
        return last
    return None


def _changed(repo, home):
    """The names of what is staged in `home`."""
    out = repo.git("diff", "--cached", "--name-only", "--no-renames", "--ignore-submodules=none", "-z", cwd=home)
    return [name for name in out.split("\0") if name]


def _left_outside(repo, home):
    """Print what is not committed in `home`: edited files that were not taken, and new files."""
    for text, args in (("Still not committed, and not let in", ("diff", "--name-only", "-z", "HEAD")),
                       ("New files, which are not added for the owner (git add those that belong, then ask "
                        "again)", ("ls-files", "--others", "--exclude-standard", "-z"))):
        names = [name for name in repo.git(*args, cwd=home).split("\0") if name]
        if names:
            print("%s:%s" % (text, "".join("\n  " + name for name in names)))


def _own_work(repo, state, answer, allowed):
    """What the owner changed in the main branch's checkout and has not committed."""
    home = repo.home()
    there = home is not None and (home / ".git").exists()
    done = _just_let_in(state, answer)
    if done:
        print("Already let in: %s is at %s by this very answer, and nothing more was taken."
              % (repo.base, done["main"][:12]))
        if answer.id is None:
            print("If the owner has said the same words about newer changes, ask them on an Orca item and "
                  "use --item, or quote more of what they said, still in their exact words.")
        if there:
            _left_outside(repo, home)
        return 0
    owner.require_unused(state, answer)
    if home is None:
        print("%s is not checked out anywhere, so there are no changes of the owner's to take. To let in "
              "a branch, name it." % repo.base)
        return 0
    if not there:
        raise Attention("%s is checked out at %s, which is not there. Reconnect it, then run this again."
                        % (repo.base, home))
    if repo.git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=home, ok=False).returncode == 0 \
            or repo.git("ls-files", "--unmerged", cwd=home):
        raise Attention("there is a merge half done in %s. Finish it or abort it (git merge --abort), then "
                        "run this again." % home)
    # What the owner staged is what they mean; without that, every edited file that Git knows.
    if not _changed(repo, home):
        repo.git("add", "--update", cwd=home)
    names = _changed(repo, home)
    if not names:
        print("Nothing to let in: no file of %s has been changed." % repo.base)
        _left_outside(repo, home)
        return 0
    title = "Owner's own change: " + ", ".join(name.replace("\n", " ") for name in names[:3])
    if len(names) > 3:
        title += " and %d more" % (len(names) - 3)
    ref = "refs/heads/%s" % repo.base
    base = repo.rev(ref)
    tree = repo.git("write-tree", cwd=home)
    commit = repo.git("commit-tree", tree, "-p", base, "-m", title, cwd=home)
    _warn_about_secrets(repo, base, commit, allowed)
    # The files and the index already hold this content, so only the branch moves.
    _land(repo, state, base, commit, [], answer,
          move=lambda old, new: repo.git("update-ref", "-m", "agent-veto: the owner's own change", ref,
                                         new, old, cwd=home))
    _left_outside(repo, home)
    return 0


def _require_committed(repo, branch):
    """Stop if a workspace of `branch` holds work that would be left behind."""
    for worktree in repo.worktrees():
        if worktree.branch == branch and worktree.exists:
            files = repo.git("--no-optional-locks", "-c", "core.quotePath=false", "status", "--porcelain",
                             "--untracked-files=normal", cwd=worktree.path)
            if files:
                raise Attention("the workspace of %s at %s holds work that is not committed:\n%s\nHave its "
                                "writer commit it, or list it in .gitignore, then run this again."
                                % (branch, worktree.path, files))


def _branch(repo, state, branch, answer, allowed):
    """One branch, merged onto the base branch without a test run."""
    # Read the queue before the branch: whatever is in it by now is this draft or an earlier one.
    queued = [entry for entry in state.waiting() if entry["branch"] == branch]
    tip = repo.rev("refs/heads/%s" % branch)
    if tip is None:
        raise Attention("there is no branch %s. Check the name, then run this again." % branch)
    base = repo.rev("refs/heads/%s" % repo.base)
    if repo.is_ancestor(tip, base):
        for entry in queued:
            if repo.is_ancestor(entry["commit"], base):  # the last run was cut off before this
                state.drop(entry)
        print("%s is already in %s." % (branch, repo.base))
        return 0
    owner.require_unused(state, answer)
    _require_committed(repo, branch)
    with state.temporary_checkout(base, "allow") as checkout:
        conflicts = repo.combine(checkout, branch, tip)
        merged = repo.git("rev-parse", "HEAD", cwd=checkout)
    if conflicts:
        state.append("back", branch=branch, commit=tip, why="conflict", detail=conflicts, log=None)
        print("Sent back: %s clashes with %s in:%s\nIts writer merges %s into the branch, settles these "
              "files and commits. The owner's answer was not used and still holds."
              % (branch, repo.base, "".join("\n  " + name for name in conflicts), repo.base))
        return 1
    _warn_about_secrets(repo, base, merged, allowed)
    _land(repo, state, base, merged, [branch], answer)
    for entry in queued:
        state.drop(entry)
    return 0
