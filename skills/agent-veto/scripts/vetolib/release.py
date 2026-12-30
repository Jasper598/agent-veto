"""veto release (handbook 4.4): list what a version holds, and tag it on the owner's word.

Without an answer it runs the full test on the main branch, unless that very commit has passed it
before with the commands of now (a fast test or a change of documentation only does not count), and
prints what the owner has to see; the list is recorded as a "preview". With the owner's answer, which
has to be newer than that list, it writes down the "release" and then makes the annotated tag, in
that order: a tag that failed, or a cut in between, is made good by running the command again,
without asking the owner again. It pushes nothing.
"""

import sys
from datetime import datetime

from vetolib import config, door, merge, osutil, owner, safe_mode, versions
from vetolib.repo import Attention
from vetolib.state import State, timestamp


def run(repo, args):
    state = State(repo)
    version = versions.require_name(repo, args.version)
    try:
        with state.lock(), safe_mode.shut_on_fault(repo, "release"):
            safe_mode.require_none(repo)  # another command may have entered it while this one waited
            _check_door(repo, state)
            door.settle(repo, state)
            settings = config.load(repo)
            record = state.entries()
            main = repo.branch_tip(repo.base)
            released = _release_of(record, version)
            if released and released["main"] == main:  # the owner's word is on record: only the tag is left
                return _tag(repo, version, released)
            _require_no_tag(repo, version, released)
            if args.item is None and args.said is None:
                _require_ready(repo, state, settings, version, args.no_look)
                _preview(repo, state, settings, version, main, args.no_look)
                return 0
            return _release(repo, state, settings, version, main, args)
    except KeyboardInterrupt:
        raise Attention("stopped before it was done. Run the same command again: it goes on from what is on "
                        "record.") from None


def _check_door(repo, state):
    """door.check() once more under the lock, telling about every hook that had to be written again."""
    written = []
    try:
        door.check(repo, state, written)
    finally:
        for place in written:
            print("veto: the hook at %s was missing or not as it should be while this command waited, and has "
                  "been written again: tell the owner." % place, file=sys.stderr)


# --- what both steps require


def _release_of(record, version):
    """The last "release" entry of `version` since it was last started, or None."""
    for entry in reversed(record):
        if entry.get("kind") in ("start", "release") and entry.get("version") == version:
            return entry if entry["kind"] == "release" else None
    return None


def _require_no_tag(repo, version, released):
    """Stop if there is no release left to be made: the tag is there already, or the main branch has
    moved past the commit of `released`, the "release" entry of this version, if there is one."""
    there = versions.tagged(repo, version)
    if released and there == released["main"]:
        raise Attention("%s is released already: the tag %s is at %s, and %s has moved on since. Write the plan "
                        "of the next version." % (version, version, there[:12], repo.base))
    if released and not there:
        raise Attention("%s is on record as released at %s, but its tag was never made, and %s has moved since. "
                        "veto does not tag a commit that %s has moved past: the owner can make the tag by hand "
                        "(git tag -a %s %s), or veto start %s opens it again, to be released anew."
                        % (version, released["main"][:12], repo.base, repo.base, version,
                           released["main"][:12], version))
    if there:
        raise Attention("there is a tag %s already, at %s. veto neither moves nor takes over a tag: the owner has "
                        "to delete or rename it, then run veto release %s again." % (version, there[:12], version))


def _require_ready(repo, state, settings, version, no_look):
    """What both steps need: `version` is open, nothing waits to go in, and the last look at its code
    is answered, unless the owner says that no look is needed. Without [policy] require_code_look,
    none need have been asked for, but one that was is waited for all the same."""
    record = state.entries()
    opened = versions.open_version(record)
    if opened is None:
        raise Attention("no version is open, so there is nothing to release. When the owner agrees to a plan, "
                        "veto start <version> opens one.")
    if opened != version:
        raise Attention("%s is not the open version, %s is: only the open one can be released."
                        % (version, opened))
    waiting = state.still_waiting()[0]
    if waiting:
        raise Attention("these still wait to go into %s: %s. Run veto merge, then veto release %s again."
                        % (repo.base, ", ".join(entry["branch"] for entry in waiting), version))
    if no_look:
        return
    look = versions.last_look(record, "code", version)
    if look is None:
        if not settings.policy.require_code_look:
            return
        raise Attention("nobody has looked at the code of %s yet. Run veto look code %s and tell the owner what "
                        "comes of it. If the owner says that no look is needed, add --no-look." % (version, version))
    missing = versions.unanswered(repo, look)
    if missing:
        raise Attention("the latest look at the code of %s is not answered yet: %s. Wait for it. If its adviser "
                        "failed or it takes more than an hour, run veto look code %s --next"
                        % (version, ", ".join(str(part.get("answer_file")) for part in missing), version))


# --- step 1: the list for the owner


def _preview(repo, state, settings, version, main, no_look):
    """Test `main` if need be, print the list and record it. Call after _require_ready()."""
    tested_at, sig = None, None
    if settings.test:
        sig = config.test_sig(settings)
        tested_at = versions.tested_at(state.entries(), main, sig) or _test(repo, state, settings, version, main)
    record = state.entries()  # anew: more may have been written down while the tests ran
    shown = _shown(repo, record, version, main, tested_at)
    print(shown)
    # The same list again is not written down again: the owner's answer has to be newer than the record.
    last = versions.last_preview(record)
    if last is None or (last["version"], last["main"], last["shown"], last.get("test_sig")) != (
            version, main, shown, sig):
        state.append("preview", version=version, main=main, tested=tested_at is not None, tested_at=tested_at,
                     test_tier="full" if tested_at else "none", test_sig=sig, no_look=no_look, shown=shown)


def _test(repo, state, settings, version, main):
    """One full test run of `main`. Returns when it passed, as the record writes times."""
    print("Testing %s ..." % repo.base, flush=True)
    with merge.stoppable() as told:
        result = merge.run_tests(repo, state, settings, main, told)
    if not result.passed:
        raise Attention("the tests fail on %s at %s, so nothing was listed and nothing is released. Repair %s (a "
                        "change goes in with veto merge) or what the tests need, then run veto release %s again."
                        "\n%sTest output: %s\nIts last lines:\n%s"
                        % (repo.base, main[:12], repo.base, version, result.note + "\n" if result.note else "",
                           result.log, "\n".join("  " + line for line in merge.log_tail(result.log))))
    return timestamp()


def _shown(repo, record, version, main, tested_at):
    """The list for the owner. The same state of things gives the same text: no time of now is in it."""
    since_name, since_commit = versions.since(repo, record)
    lines = ["Release preview of %s: %s is at %s." % (version, repo.base, main[:12]), ""]
    lines.append("Tests: passed on %s. These were the full tests." % _when(tested_at) if tested_at else
                 "Tests: NOT tested, because no test command is configured.")
    lines.append(_plan_look(repo, record, version))
    look = versions.last_look(record, "code", version)
    if look and not versions.unanswered(repo, look):
        lines.append("Code look: answered; it looked at %s." % look["main"][:12])
        lines += _section("Came in after the code look",
                          ["%s %s" % (change["commit"][:12], change["raw_title"])
                           for change in versions.came_in(repo, record, look["main"], main)])
    elif look:
        lines.append("Code look: the latest one is not answered, so not all of this code has been looked at: "
                     "skipped.")
    else:
        lines.append("Code look: NOBODY has looked at this code. It was skipped.")
    lines += _section("Came in without a test run since %s" % (since_name or "veto was installed"),
                      ["%s on %s, %s" % (entry["main"][:12], _when(entry["at"]), _brought(entry))
                       for entry in versions.untested(repo, record, since_commit)])
    lines += _section("Sent back and not fixed", [_still_back(back, tip) for back, tip in
                                                  _sent_back(repo, record, main)])
    lines += ["", "Show this to the owner. When they approve it: veto release %s --item <n> (or --said "
              "%s)" % (version, osutil.in_quotes("<their exact words>"))]
    return "\n".join(lines)


def _plan_look(repo, record, version):
    """The line of the list about the look at the plan."""
    look = versions.latest_plan_look(repo, record, version)
    if look is None:
        return "Plan look: skipped; nobody looked at the plan."
    if not look.answered:
        return "Plan look: skipped; the latest one was not answered."
    return "Plan look: answered, in %s." % look.path.relative_to(repo.root).as_posix()


def _section(title, items):
    return [title + ":"] + ["  " + item for item in items or ["none"]]


def _when(at):
    return "%s %s UTC" % (at[:10], at[11:16])


def _brought(entry):
    """What an "in" entry brought in, and on whose word."""
    words = entry.get("owner")
    if entry.get("branches"):
        what = ", ".join(entry["branches"])
    elif not entry.get("outside"):
        what = "the owner's own change"
    elif words is not None:
        what = "commits from outside the door that the owner claimed"
    else:
        what = "commits that the trusted remote already had"
    if words is not None:
        return '%s: the owner said "%s"' % (what, words.replace("\n", "\n    "))
    # Without words, a branch can only have come in by veto merge when there was no test command.
    return what + ": let in by veto merge without a test command" if entry.get("branches") else what


def _sent_back(repo, record, main):
    """[(its "back" entry, the branch's commit now)] for every branch whose last refusal still stands
    at `main`, by the rule of veto status."""
    last = {entry["branch"]: (number, entry) for number, entry in enumerate(record) if entry.get("kind") == "back"}
    found = []
    for branch, (number, back) in sorted(last.items(), key=lambda item: item[1][0]):
        if back["why"] == "withdrawn" or any(entry.get("kind") == "in" and branch in entry.get("branches", ())
                                             for entry in record[number:]):
            continue
        tip = repo.branch_tip(branch)
        if tip is None:  # deleted, which withdraws it
            continue
        # What the branch holds is in main, perhaps as part of another. Files that were missed are not.
        if repo.is_ancestor(tip, main) and not (back["why"] == "uncommitted" and _uncommitted(repo, branch)):
            continue
        found.append((back, tip))
    return found


def _uncommitted(repo, branch):
    """True if a workspace of `branch` has files that are not committed, or is not there to be asked."""
    return any(not worktree.exists or repo.git("--no-optional-locks", "status", "--porcelain",
                                               "--untracked-files=normal", cwd=worktree.path)
               for worktree in repo.worktrees() if repo.same_branch(worktree.branch, branch))


def _still_back(back, tip):
    at = " at %s" % back["commit"][:12] if back["commit"] else ""
    text = "%s%s: %s (%s)" % (back["branch"], at, merge.REASONS[back["why"]][0], _when(back["at"]))
    if tip != back["commit"]:
        text += "; the branch is at %s now and has not been handed in again" % tip[:12]
    return text


# --- step 2: on the owner's word


def _release(repo, state, settings, version, main, args):
    """Record the release on the owner's answer to the last list, then tag it."""
    preview = versions.last_preview(state.entries())
    current = preview is not None and (preview["version"], preview["main"]) == (version, main)
    no_look = bool(args.no_look or current and _waived(state, version, preview))
    _require_ready(repo, state, settings, version, no_look)
    why = None
    if preview is None:
        why = "no list has been shown for %s since it was started" % version
    elif not current:
        why = "%s has moved since the list was shown" % repo.base
    elif _other_tests(settings, preview):
        why = "the test or setup commands of %s have changed since the list was shown" % config.PATH
    if why:
        _preview(repo, state, settings, version, main, no_look)
        sys.stdout.flush()  # the list first, then what to do about it
        raise Attention("%s, so nothing was released and the owner's answer was not used. Show the owner the "
                        "new list above; when they approve it, run veto release %s with their new answer "
                        "(--item or --said)." % (why, version))
    record = state.entries()
    answer = owner.read(args, repo.root)
    owner.show(answer)
    owner.require_unused(state, answer)
    owner.require_after(answer, datetime.fromisoformat(preview["at"]).timestamp(),
                        "the release preview for %s" % version)
    since_commit = versions.since(repo, record)[1]
    titles = [change["title"] for change in versions.came_in(repo, record, since_commit, main)]
    # Written down before the tag is made, so that a cut or a failed signature loses nothing.
    released = state.append("release", version=version, main=main, owner=answer.words, answer=answer.id,
                            no_look=no_look, message="\n".join(filter(str.strip, titles)) or version)
    return _tag(repo, version, released)


def _waived(state, version, preview):
    """True if the --no-look of the list `preview` still holds: no look at the code was asked for since."""
    record = state.entries()
    return bool(preview.get("no_look")) and not versions.looks_of(record[record.index(preview) + 1:], "code", version)


def _other_tests(settings, preview):
    """True if the test commands of the settings are not those of the list `preview`."""
    now = config.test_sig(settings) if settings.test else None
    if "test_sig" in preview:
        return preview["test_sig"] != now
    return preview.get("tested") is not True and now is not None  # an older veto, which did not note them


def _tag(repo, version, released):
    """Make the annotated tag that the "release" entry `released` asks for, unless it is there."""
    main = released["main"]
    there = versions.tagged(repo, version)
    if there == main:
        print("%s is tagged at %s already." % (version, main[:12]))
        return 0
    if there:
        raise Attention("there is a tag %s already, at %s, and the record says %s is released at %s. veto moves "
                        "no tag: the owner has to delete or rename it, then run veto release %s again."
                        % (version, there[:12], version, main[:12], version))
    # "whitespace" keeps titles that begin with "#". Whether the tag is signed is the owner's Git setting.
    done = repo.git("tag", "-a", "--cleanup=whitespace", "-F", "-", version, main,
                    input=released["message"] + "\n", ok=False)
    if done.returncode:
        raise Attention("%s is on record as released at %s, but Git could not make the tag:\n%s\nSee to what Git "
                        "says, then run veto release %s again: no new answer is needed."
                        % (version, main[:12], done.stderr.strip(), version))
    print("%s is released: the tag %s is at %s. veto neither pushes nor publishes it; that is the owner's to do."
          % (version, version, main[:12]))
    return 0
