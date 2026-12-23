"""veto status: how things stand and what to do next, for a lead that starts from nothing.

It moves nothing and runs no tests. It writes only what every command writes: a missing hook, and
the record of a move that a power cut left unrecorded.

In safe mode veto.py has said so before this runs; the only thing to do next is then to tell the
owner and wait.
"""

import os
import shlex
import sys

from vetolib import config, door, install, safe_mode
from vetolib.merge import REASONS
from vetolib.repo import Attention
from vetolib.state import State


def run(repo, args):
    state = State(repo)
    # Never wait: whoever asks is told at once, also in the middle of somebody's test run.
    with state.lock(wait=False) as alone:
        if not alone:
            print("A veto command is running right now (merge or allow), so what follows may change.\n")
        safe = safe_mode.current(repo)
        wrong = ["veto is in safe mode"] if safe else []  # what makes this command exit 2
        fault = None
        if not _ordinary(repo):  # the self-test needs a branch; what to do about it is said below
            wrong.append("the door cannot be tested")
            print("door: cannot be tested until %s is an ordinary branch again" % repo.base)
        else:
            fault = _door(repo, state)
            if fault:
                wrong.append("the door is not locked")
                print("door: " + fault)
            else:
                print("door: locked")
        bad_settings = _settings(repo)
        if bad_settings:
            wrong.append("the settings cannot be used")
            print("settings: " + bad_settings)
        outside = None
        if alone:  # otherwise a move that is under way looks like one from outside
            try:
                healed = door.settle(repo, state)
            except door.Outside as error:
                outside = error
                wrong.append("%s was changed outside the door" % repo.base)
                # In safe mode nobody is asked to claim anything: veto allow does not run.
                print("\n%s" % (error.facts if safe else error))
            else:
                if healed:
                    print("\nA move of %s to %s had not been written down; it is now."
                          % (repo.base, healed["main"][:12]))
        record = state.entries()
        main = _recorded(record)
        waiting, gone = state.still_waiting()
        back = _sent_back(repo, record, main, waiting)
        _show_main(repo, record)
        _show_waiting(repo, waiting)
        _show_gone(gone)
        _show_back(back)
        # While another command runs, what it is moving would look like a leftover.
        left = repo.left_by_merge(repo.home()) if alone else None
        _show_left(repo, left)
        if safe:
            _show_next_in_safe_mode(repo, outside, left)
        else:
            _show_next(repo, alone, fault, bad_settings, outside, left, waiting, back)
    if wrong:
        sys.stdout.flush()
        raise Attention("%s. See above for what to do." % " and ".join(wrong))
    return 0


def _symbolic(repo):
    return repo.git("symbolic-ref", "-q", "refs/heads/" + repo.base, ok=False).returncode == 0


def _ordinary(repo):
    """True if the main branch is there and is not a symbolic ref."""
    return repo.branch_tip(repo.base) is not None and not _symbolic(repo)


def _settings(repo):
    """Why the settings cannot be used, or None."""
    try:
        config.load(repo)
    except Attention as bad:
        return str(bad)
    return None


def _door(repo, state):
    """What is wrong with the door, from every worktree's own self-test, or None."""
    try:
        install.verify_door(repo, state)
    except Attention as fault:
        return str(fault)
    return None


# --- what is on record


def _recorded(record):
    """Where the record says the main branch stands: what came in through the door."""
    return next((e["main"] for e in reversed(record) if e["kind"] in ("init", "in")), None)


def _has(repo, main, commit):
    """True if `commit` is in `main`. False also for a commit that Git no longer knows."""
    return main is not None and repo.git("merge-base", "--is-ancestor", commit, main, ok=False).returncode == 0


def _may_hold_uncommitted(repo, branch):
    """True if a workspace of `branch` has files that are not committed, or is not there to be asked."""
    return any(not worktree.exists or repo.git("--no-optional-locks", "status", "--porcelain",
                                               "--untracked-files=normal", cwd=worktree.path)
               for worktree in repo.worktrees() if worktree.branch == branch)


def _sent_back(repo, record, main, waiting):
    """[(its "back" entry, the branch's commit now)] for every branch whose last refusal still stands."""
    last = {e["branch"]: (number, e) for number, e in enumerate(record) if e["kind"] == "back"}
    found = []
    for branch, (number, back) in sorted(last.items(), key=lambda item: item[1][0]):
        if back["why"] == "withdrawn" or any(e["kind"] == "in" and branch in e["branches"] for e in record[number:]):
            continue
        tip = repo.branch_tip(branch)
        if tip is None:
            continue
        if any(entry["branch"] == branch and entry["at"] > back["at"] for entry in waiting):
            continue  # a newer draft is in the queue
        # What the branch holds now is in main, perhaps as part of another. Files that were missed
        # are not: only the workspace can tell about those.
        if _has(repo, main, tip) and not (back["why"] == "uncommitted" and _may_hold_uncommitted(repo, branch)):
            continue
        found.append((back, tip))
    return found


# --- the report


def _when(at):
    return "%s %s UTC" % (at[:10], at[11:16])


def _title(repo, commit):
    found = repo.git("log", "-1", "--no-show-signature", "--format=%s", commit, ok=False)
    return ' "%s"' % found.stdout.rstrip("\n") if found.returncode == 0 else ""


def _show_main(repo, record):
    now = repo.branch_tip(repo.base)
    print("\nmain: %s is gone" % repo.base if now is None else
          "\nmain: %s is at %s%s" % (repo.base, now[:12], _title(repo, now)))
    last = next((e for e in reversed(record) if e["kind"] == "in"), None)
    if last is None:
        print("  nothing has come in since veto was installed")
        return
    if last["branches"]:
        what = ", ".join(last["branches"])
    elif not last["outside"]:
        what = "the owner's own change"
    elif last["owner"] is not None:
        what = "commits from outside the door that the owner claimed"
    else:
        what = "commits that the trusted remote already had"
    print("  last in: %s, on %s, %s" % (what, _when(last["at"]), "tested" if last["tested"] else "NOT tested"))


def _show_waiting(repo, waiting):
    if not waiting:
        print("\nwaiting to go in: nothing")
        return
    print("\nwaiting to go in (%d):" % len(waiting))
    for entry in waiting:
        print("  %s at %s%s, handed in %s" % (entry["branch"], entry["commit"][:12],
                                             _title(repo, entry["commit"]), _when(entry["at"])))
        if repo.branch_tip(entry["branch"]) is None:
            print("    its branch is deleted: that withdraws it, and the next veto merge takes it off the queue")


def _show_gone(gone):
    for entry in gone:
        print("  withdrawn: %s at %s, whose commit is not in the repository any more; the next veto merge takes "
              "it off the queue" % (entry["branch"], entry["commit"][:12]))


def _show_back(sent_back):
    if not sent_back:
        print("\nsent back and not fixed: nothing")
        return
    print("\nsent back and not fixed (%d):" % len(sent_back))
    for back, tip in sent_back:
        at = " at %s" % back["commit"][:12] if back["commit"] else ""
        print("  %s%s: %s (%s)" % (back["branch"], at, REASONS[back["why"]][0], _when(back["at"])))
        for line in back["detail"]:
            print("    " + line)
        if back["log"]:
            print("    test output: %s" % back["log"])
        if tip != back["commit"]:
            print("    The branch has changed since (now at %s) and has not been handed in again." % tip[:12])


def _show_left(repo, left):
    if left:
        print("\nThe checkout of %s at %s holds the files of %s (at %s), which is not in %s: most likely a git "
              "merge that the door refused left them there." % (repo.base, repo.home(), left[0], left[1][:12],
                                                               repo.base))


def _git_in(folder):
    return "git -C " + shlex.quote(str(folder))


def _move_back(repo, outside):
    """The commands that undo a change from outside; the hook would refuse plain Git.

    They are chained, so that what one of them cannot do stops the rest: nothing is moved unless the
    commits are saved, nothing of the owner's is written over, and main is only moved from the commit
    the owner was told about.
    """
    move = "git -c core.hooksPath=/dev/null -C %s update-ref" % shlex.quote(str(repo.root))
    ref = "refs/heads/" + repo.base
    if not _ordinary(repo):
        return ["%s --no-deref %s %s" % (move, ref, outside.was)]
    commands = []
    saved = "outside-the-door-" + outside.now[:12]
    kept = repo.branch_tip(saved)
    if kept is None or not repo.is_ancestor(outside.now, kept):  # not there yet, from an earlier try
        commands.append("%s branch %s %s" % (_git_in(repo.root), saved, outside.now))
    home = repo.home()
    if home is not None:
        # Keeps what is staged or edited, or refuses; and it touches no other branch.
        commands.append("%s read-tree -m -u %s %s" % (_git_in(home), outside.now, outside.was))
    commands.append("%s %s %s %s" % (move, ref, outside.was, outside.now))
    return commands


def _in_the_way(repo, outside):
    """Files in the checkout of main where moving back puts files again.

    Git stops for most of them, but writes over an ignored one without a word.
    """
    home = repo.home()
    if not _ordinary(repo) or home is None or not (home / ".git").exists():
        return []
    gone = repo.git("diff-tree", "-r", "--no-renames", "--diff-filter=D", "--name-only", "-z", outside.was,
                    outside.now, ok=False).stdout
    tracked = set(repo.git("ls-tree", "-r", "--name-only", "-z", outside.now).split("\0"))
    found = []
    for name in filter(None, gone.split("\0")):
        parts = name.split("/")
        for length in range(1, len(parts) + 1):  # a file where one of its folders was is in the way too
            path = "/".join(parts[:length])
            there = home / path
            if os.path.lexists(there) and path not in tracked \
                    and (length == len(parts) or there.is_symlink() or not there.is_dir()):
                found.append(path)
                break
    return sorted(set(found))


def _show_next(repo, alone, fault, bad_settings, outside, left, waiting, sent_back):
    steps = []
    if not alone:
        steps.append("Wait for the running command to finish, then run veto status again.")
    if fault:
        steps.append("Lock the door before anything else: do what is said under door above, then run veto "
                     "status again.")
    if bad_settings:
        steps.append("Correct %s as said under settings; veto merge and veto allow stop until then."
                     % config.PATH)
    if outside:
        if outside.forward:
            ask = ("Ask the owner about the commits listed above, on their own and before anything else goes "
                   "in. If they are the owner's and stay: veto allow --outside --said '<the owner's exact "
                   "words>' (or --item <n>). If not, the owner moves %s back, or tells you to:" % repo.base)
        else:
            ask = ("Tell the owner what is said above; nothing can go in before %s is back where it stood. "
                   "The owner does that, or tells you to:" % repo.base)
        ask += (" Their yes may come much later: after it, run veto status again and run what it prints then, "
                "never older commands.")
        steps.append(ask + _how_to_move_back(repo, outside))
    if left:
        steps.append("Before anything else goes in, above all before any veto allow, clear what the refused "
                     "git merge left. It keeps what the owner has not committed, or refuses:\n      "
                     "%s read-tree -m -u %s %s" % (_git_in(repo.home()), left[1], repo.branch_tip(repo.base)))
    for back, tip in sent_back:
        branch = back["branch"]
        if tip != back["commit"]:
            steps.append("%s has changed since it was sent back. When its writer says it is done: veto merge %s"
                         % (branch, shlex.quote(branch)))
        else:
            steps.append("Give %s's reason, as printed above, to the AI that wrote it, in its old chat: %s "
                         "When that is done: veto merge %s"
                         % (branch, REASONS[back["why"]][1], shlex.quote(branch)))
    if waiting and alone:
        steps.append("Run veto merge: it tests what is waiting and lets in what passes.")
    if not steps:
        steps.append("Nothing is waiting and nothing needs fixing. Give out the next task, if there is one; "
                     "when its writer has committed: veto merge <branch>")
    _print_next(steps)


def _show_next_in_safe_mode(repo, outside, left):
    steps = ["Tell the owner what is said at the top about safe mode, and wait for their word. Until then "
             "change nothing."]
    if outside:
        steps.append("Safe mode cannot end before %s is back where it stood; veto allow does not run in it. "
                     "The owner moves it back, or tells you to. Their yes may come much later: after it, run "
                     "veto status again and run what it prints then, never older commands.%s"
                     % (repo.base, _how_to_move_back(repo, outside)))
    if left:
        steps.append("Leave the files of %s in the checkout of %s as they are. Clear them away after safe mode "
                     "has ended: veto status prints the command then." % (left[0], repo.base))
    _print_next(steps)


def _how_to_move_back(repo, outside):
    """The end of a step: what has to be moved aside first, and the commands."""
    text = ""
    files = _in_the_way(repo, outside)
    if files:
        text = ("\n    First ask the owner to move these aside; moving back puts files there again, and "
                "Git writes over an ignored one without a word:" + "".join("\n      " + name for name in files))
    return text + "\n      " + " && \\\n      ".join(_move_back(repo, outside))


def _print_next(steps):
    print("\nnext:")
    for step in steps:
        print("  - " + step)
