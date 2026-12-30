"""veto allow (handbook 4.2): let in one thing on the owner's word, without a test run."""

import sys

from vetolib import config, door, leaks, osutil, owner, safe_mode
from vetolib.repo import Attention
from vetolib.state import State


def run(repo, args):
    state = State(repo)
    allowed = config.load(repo).secrets_ok
    with state.lock(), safe_mode.shut_on_fault(repo, "allow"):
        safe_mode.require_none(repo)  # another command may have entered it while this one waited
        healed = outside = None
        try:
            healed = door.settle(repo, state)
        except door.Outside as moved:
            outside = moved
        # What the trusted remote has was not a command of ours that a cut stopped.
        if healed and not (healed["outside"] and healed["owner"] is None):
            return _report_cut(repo, state, healed)
        answer = owner.read(args, repo.root)
        owner.show(answer)
        if args.outside and args.branch is not None:
            raise Attention("--outside claims commits that are on %s already: leave out the branch." % repo.base)
        if outside:
            return _claim(repo, state, args, answer, outside, allowed)
        if args.outside:
            return _nothing_outside(repo, state, answer)
        if args.branch is None:
            return _own_work(repo, state, answer, allowed)
        return _branch(repo, state, args.branch, answer, allowed)


def _print_commits(repo, old, new):
    for line in repo.git("log", "--reverse", "--no-show-signature", "--format=%h %s",
                         "%s..%s" % (old, new)).split("\n"):
        print("  " + line)


def _report_cut(repo, state, healed):
    """The last move was cut off before its record was written: say what came in, and do no more.

    The answer passed to this run is not even read: it may be about something else.
    """
    main = healed["main"]
    for entry in state.waiting():  # the drafts that came in with it must not be merged again
        if entry["branch"] in healed["branches"] and repo.rev(entry["commit"]) and repo.is_ancestor(
                entry["commit"], main):
            state.drop(entry)
    previous = [entry["main"] for entry in state.entries() if entry.get("kind") in ("init", "in")][-2]
    print("The last move of %s had been cut off before it was written down. It is recorded now; this came "
          "in:" % repo.base)
    _print_commits(repo, previous, main)
    if healed["branches"]:
        print("Branches: %s" % ", ".join(healed["branches"]))
    if healed["owner"] is not None:
        print("On the owner's word: %s" % healed["owner"])
    home = repo.home()
    if home is not None and (home / ".git").exists():
        _left_outside(repo, home)
    print("Nothing else was done, and no answer was used. For anything that is still to go in (newer work, "
          "other files, another branch), ask the owner again.")
    return 0


def _warn_about_secrets(repo, old, new, allowed):
    """The owner's word is enough to let them in, but not to keep quiet about them."""
    for leak in leaks.find(repo, old, new, allowed):
        print("veto: warning: %s%s in commit %s looks like it holds a secret (%s). It is let in all the "
              "same; if it is real, replace it." % (leak.path, ":%d" % leak.line if leak.line else "",
                                                    leak.commit[:12], leak.kind), file=sys.stderr)


def _land(repo, state, old, new, branches, answer, **options):
    """door.land() on the owner's word, then say what came in."""
    try:
        door.land(repo, state, old, new, branches, False, answer.words, answer.id, tier="none", **options)
    except Attention as refused:
        raise Attention("%s was not moved:\n%s\nSee to what is named there, then run the same command again."
                        % (repo.base, refused)) from None
    print("Let in on the owner's word, without a test run:")
    _print_commits(repo, old, new)


def _claim(repo, state, args, answer, outside, allowed):
    """Commits that are on the base branch already, without having come through the door."""
    if not outside.forward:
        raise outside
    if not args.outside:
        raise Attention("%s\nThese commits need the owner's word on their own, before anything else: show "
                        "them to the owner and ask about them and nothing else. If the owner says they are "
                        "theirs, run veto allow --outside with that answer (--item or --said), without a "
                        "branch. The answer passed now was not used." % outside)
    owner.require_unused(state, answer)
    _warn_about_secrets(repo, outside.was, outside.now, allowed)
    _land(repo, state, outside.was, outside.now, [], answer, outside=True, move=lambda old, new: None)
    print("They were on %s already and are now claimed as the owner's. Nothing else was let in." % repo.base)
    return 0


def _just_let_in(state, answer, claimed=False):
    """The last thing that came in, if it was the owner's own work and came by this very answer.

    That is how a command that was run again finds its work done. Without an id, the same words are
    all there is to go by. With `claimed`, only commits claimed from outside the door count.
    """
    last = next((e for e in reversed(state.entries()) if e.get("kind") == "in"), None)
    if (last and last["branches"] == [] and last["answer"] == answer.id and last["owner"] == answer.words
            and (last["outside"] or not claimed)):
        return last
    return None


def _nothing_outside(repo, state, answer):
    """--outside, and every commit on the base branch came through the door."""
    done = _just_let_in(state, answer, claimed=True)
    if done:
        print("Already claimed: %s is at %s by this very answer." % (repo.base, done["main"][:12]))
        return 0
    raise Attention("there are no commits from outside the door on %s: nothing to claim, and the answer was "
                    "not used. Leave out --outside to let in something else." % repo.base)


def _changed(repo, home):
    """The names of what is staged in `home`."""
    out = repo.git("diff", "--cached", "--name-only", "--no-renames", "--ignore-submodules=none", "-z", cwd=home)
    return [name for name in out.split("\0") if name]


def _left_outside(repo, home):
    """Print what is not committed in `home`: edited files that were not taken, and new files."""
    def names(*args):
        return [name for name in repo.git(*args, "-z", cwd=home).split("\0") if name]

    # A file that `git add -N` only registered shows as added against HEAD: it is a new file.
    edited = names("diff", "--no-renames", "--name-only", "--diff-filter=a", "HEAD")
    new = names("ls-files", "--others", "--exclude-standard")
    new += names("diff", "--no-renames", "--name-only", "--diff-filter=A", "HEAD")
    for text, files in (("Still not committed, and not let in", edited),
                        ("New files, which are not added for the owner (git add those that belong, then ask "
                         "again)", new)):
        if files:
            print("%s:%s" % (text, "".join("\n  " + name for name in files)))


def _stage_old_files(repo, home):
    """Stage every edited or deleted file that Git has, and nothing new.

    `git add --update` would also take in the content of files that `git add -N` only registered.
    """
    for kinds, how in (("D", ("--force-remove",)), ("MT", ())):
        files = repo.git("diff", "--no-renames", "--name-only", "--diff-filter=" + kinds,
                         "--ignore-submodules=none", "-z", "HEAD", cwd=home)
        if files:
            repo.git("update-index", *how, "-z", "--stdin", input=files, cwd=home)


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
    base = repo.branch_tip(repo.base)
    left = repo.left_by_merge(home)
    if left:
        name, commit = left
        raise Attention("what is staged in %s is exactly %s, which has not come in: a git merge that the door "
                        "refused left its files there, and they are not the owner's own change. Clear them "
                        "away with this command, then run this again:\n  git -C %s read-tree -m -u %s %s"
                        % (home, name, osutil.quote(str(home)), commit, base))
    # What the owner staged is what they mean; without that, every edited or deleted file that Git has.
    if not _changed(repo, home):
        _stage_old_files(repo, home)
    names = _changed(repo, home)
    if not names:
        print("Nothing to let in: no file of %s has been changed." % repo.base)
        _left_outside(repo, home)
        return 0
    title = "Owner's own change: " + ", ".join(name.replace("\n", " ") for name in names[:3])
    if len(names) > 3:
        title += " and %d more" % (len(names) - 3)
    ref = "refs/heads/%s" % repo.base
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
        if repo.same_branch(worktree.branch, branch):
            if not worktree.exists:
                print("veto: warning: the workspace of %s at %s is not there, so work left uncommitted in it "
                      "cannot be checked." % (branch, worktree.path), file=sys.stderr)
                continue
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
    tip = repo.branch_tip(branch)
    if tip is None:
        raise Attention("there is no branch %s. Check the name, then run this again." % branch)
    _require_committed(repo, branch)
    base = repo.branch_tip(repo.base)
    if repo.is_ancestor(tip, base):
        for entry in queued:
            # The first: the last run was cut off before this. A commit that is gone is left to veto merge.
            if repo.rev(entry["commit"]) and repo.is_ancestor(entry["commit"], base):
                state.drop(entry)
        print("%s is already in %s." % (branch, repo.base))
        return 0
    owner.require_unused(state, answer, branch)
    with state.temporary_checkout(base, "allow") as checkout:
        conflicts = repo.combine(checkout, branch, tip)
        merged = repo.git("rev-parse", "HEAD", cwd=checkout)
    if conflicts:
        state.append("back", branch=branch, commit=tip, why="conflict", detail=conflicts, log=None,
                     answer=answer.id)
        print("Sent back: %s clashes with %s in:%s\nIts writer merges %s into the branch, settles these "
              "files and commits. The owner's answer still holds, for this branch only."
              % (branch, repo.base, "".join("\n  " + name for name in conflicts), repo.base))
        return 1
    _warn_about_secrets(repo, base, merged, allowed)
    for entry in queued:
        if entry["commit"] != tip:
            state.drop(entry)  # an old draft: if the power goes after the move, it must not come in later
    _land(repo, state, base, merged, [branch], answer)
    for entry in queued:
        state.drop(entry)
    return 0
