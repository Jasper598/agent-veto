"""veto status: how things stand and what to do next, for a lead that starts from nothing.

It moves nothing and runs no tests. It writes only what every command writes: a missing hook, and
the record of a move that a power cut left unrecorded.
"""

import shlex
import sys

from vetolib import door, install
from vetolib.merge import REASONS
from vetolib.repo import Attention
from vetolib.state import State


def run(repo, args):
    state = State(repo)
    # Never wait: whoever asks is told at once, also in the middle of somebody's test run.
    with state.lock(wait=False) as alone:
        if not alone:
            print("A veto command is running right now (merge or allow), so what follows may change.\n")
        wrong = []  # what makes this command exit 2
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
        outside = None
        if alone:  # otherwise a move that is under way looks like one from outside
            try:
                healed = door.settle(repo, state)
            except door.Outside as error:
                outside = error
                wrong.append("%s was changed outside the door" % repo.base)
                print("\n%s" % error)
            else:
                if healed:
                    print("\nA move of %s to %s had not been written down; it is now."
                          % (repo.base, healed["main"][:12]))
        record = state.entries()
        main = _recorded(record)
        waiting = _waiting(repo, state, record, main)
        back = _sent_back(repo, record, main, waiting)
        _show_main(repo, record)
        _show_waiting(repo, waiting)
        _show_back(back)
        _show_next(repo, alone, fault, outside, waiting, back)
    if wrong:
        sys.stdout.flush()
        raise Attention("%s. See above for what to do." % " and ".join(wrong))
    return 0


def _symbolic(repo):
    return repo.git("symbolic-ref", "-q", "refs/heads/" + repo.base, ok=False).returncode == 0


def _ordinary(repo):
    """True if the main branch is there and is not a symbolic ref."""
    return repo.rev("refs/heads/" + repo.base) is not None and not _symbolic(repo)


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


def _waiting(repo, state, record, main):
    """The queued drafts that are still to be judged."""
    answered = {(e["branch"], e["commit"]): e["at"] for e in record if e["kind"] == "back"}
    return [entry for entry in state.waiting()
            if not _has(repo, main, entry["commit"])
            and answered.get((entry["branch"], entry["commit"]), "") <= entry["at"]]


def _sent_back(repo, record, main, waiting):
    """[(its "back" entry, the branch's commit now)] for every branch whose last refusal still stands."""
    last = {e["branch"]: (number, e) for number, e in enumerate(record) if e["kind"] == "back"}
    found = []
    for branch, (number, back) in sorted(last.items(), key=lambda item: item[1][0]):
        if any(e["kind"] == "in" and branch in e["branches"] for e in record[number:]):
            continue
        tip = repo.rev("refs/heads/" + branch)
        if tip is None:
            continue
        if any(entry["branch"] == branch and entry["at"] > back["at"] for entry in waiting):
            continue  # a newer draft is in the queue
        commit = back["commit"]
        # It may have come in as part of something else. A writer that committed nothing was in main
        # before it was sent back, so that does not count.
        if commit and _has(repo, main, commit) and not _has(repo, _recorded(record[:number]), commit):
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
    now = repo.rev("refs/heads/" + repo.base)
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


def _move_back(repo, outside):
    """What the owner runs to undo a change from outside. The hook would refuse plain Git."""
    git = "git -c core.hooksPath=/dev/null"
    ref = "refs/heads/" + repo.base
    lines = []
    if outside.now is not None and outside.commits:
        lines.append("git branch outside-the-door-%s %s" % (outside.now[:12], outside.now))
    home = repo.home()
    if _ordinary(repo) and home is not None and (home / ".git").exists():
        # Keeps what the owner has not committed, or refuses.
        lines.append("%s -C %s reset --keep %s" % (git, shlex.quote(str(home)), outside.was))
    else:
        lines.append("%s -C %s update-ref --no-deref %s %s" % (git, shlex.quote(str(repo.root)), ref, outside.was))
    return lines


def _show_next(repo, alone, fault, outside, waiting, sent_back):
    steps = []
    if not alone:
        steps.append("Wait for the running command to finish, then run veto status again.")
    if fault:
        steps.append("Lock the door before anything else: do what is said under door above, then run veto "
                     "status again.")
    if outside:
        if outside.forward:
            ask = ("Ask the owner about the commits listed above; nothing else can go in before that. If "
                   "they are the owner's and stay: veto allow --said '<the owner's exact words>' (or --item "
                   "<n>), without a branch. If not, the owner moves %s back, or tells you to:" % repo.base)
        else:
            ask = ("Tell the owner what is said above; nothing can go in before %s is back where it stood. "
                   "The owner does that, or tells you to:" % repo.base)
        steps.append(ask + "".join("\n      " + line for line in _move_back(repo, outside)))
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
    print("\nnext:")
    for step in steps:
        print("  - " + step)
