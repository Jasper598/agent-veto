"""veto status: how things stand and what to do next, for a lead that starts from nothing.

It moves nothing and runs no tests. It writes only what every command writes: a missing hook, and
the record of a move that a power cut left unrecorded. snapshot() is the same for veto panel, which
asks every few seconds: it writes nothing at all.

What to do next is the table in handbook 4.7, read from the top: what is left unfinished with the
door, the settings, the main branch or the queue comes first; after that, where the version stands.

In safe mode veto.py has said so before this runs; the only thing to do next is then to tell the
owner and wait.
"""

import os
import sys
from pathlib import Path

import vetolib
from vetolib import config, door, install, leaks, osutil, safe_mode, versions
from vetolib.merge import REASONS, log_tail
from vetolib.repo import Attention, Repo
from vetolib.state import State, timestamp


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
        settings, bad_settings = _settings(repo)
        if bad_settings:
            wrong.append("the settings cannot be used")
            print("settings: " + bad_settings)
        else:
            _show_roles_and_rules(settings)
        policy = settings.policy if settings else config.Policy()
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
        _show_version(repo, record, policy)
        if not safe:  # there, nothing is to be changed
            _show_workspaces(repo, record)
        _show_waiting(repo, waiting)
        _show_gone(gone)
        _show_back(back)
        # While another command runs, what it is moving would look like a leftover.
        left = repo.left_by_merge(repo.home()) if alone else None
        _show_left(repo, left)
        _print_next(_steps_in_safe_mode(repo, outside, left) if safe else
                    _next_steps(repo, record, alone, fault, bad_settings, outside, left, waiting, back, policy))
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
    """(the settings, None), or (None, why they cannot be used)."""
    try:
        return config.load(repo), None
    except Attention as bad:
        return None, str(bad)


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
               for worktree in repo.worktrees() if repo.same_branch(worktree.branch, branch))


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


def _show_roles_and_rules(settings):
    """[lead] and the rules that are on: whoever takes over the work reads them here first."""
    lead = settings.lead
    if lead:
        how = {"cli": ", ".join(filter(None, (lead.agent, lead.model, lead.effort))),
               "command": "the command " + " ".join(lead.command.split()),
               "api": "%s at %s" % (lead.model, lead.api_base)}[lead.mode]
        print("\nlead: " + leaks.blanked("%s (%s)" % (lead.name, how) if lead.name else how))
        for line in leaks.blanked(lead.role_prompt).splitlines():
            print("  " + line)
    rules = [rule for rule in settings.rules if rule.enabled]
    if rules:
        print("\nrules of the project that are on, each with whom it is for:")
        for rule in rules:
            print("  - [%s] %s" % (rule.scope, "\n    ".join(leaks.blanked(rule.text).strip().splitlines())))


def _when(at):
    return "%s %s UTC" % (at[:10], at[11:16])


def _title(repo, commit):
    found = repo.git("log", "-1", "--no-show-signature", "--format=%s", commit, ok=False)
    return ' "%s"' % found.stdout.rstrip("\n") if found.returncode == 0 else ""


# What "last in" says was run for what came in (versions.tier_of).
_RUN = {"full": "tested", "fast": "fast-tested (full suite runs at release)",
        "docs": "docs-only (tests skipped by policy; full suite runs at release)"}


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
    print("  last in: %s, on %s, %s" % (what, _when(last["at"]), _RUN.get(versions.tier_of(last), "untested")))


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


# --- the version and the advice on it


def _show_version(repo, record, policy):
    start = versions.last_start(record)
    if start is None:
        new = versions.new_plans(repo, record)
        print("\nversion: none is open%s" % ("" if new else ", and there is no new plan"))
        for version in new:
            print("  new plan %s: %s" % (version, _plan_look_words(repo, record, version, policy)))
        return
    print("\nversion: %s is open since %s" % (start["version"], _when(start["at"])))
    look = versions.last_look(record, "code", start["version"])
    if look is None:
        print("  its code has not been looked at yet%s"
              % ("" if policy.require_code_look else ", which the project's policy does not require"))
        return
    print("  look at its code, asked on %s:" % _when(look["at"]))
    for part in look["parts"]:
        answer = ("answered in %s" % part["answer_file"] if versions.part_answered(repo, part)
                  else "not answered yet")
        print("    %s: %s" % (part.get("feature") or "all of it", answer))


def _plan_look_words(repo, record, version, policy):
    look = versions.latest_plan_look(repo, record, version)
    if look is None:
        return "not looked at yet%s" % ("" if policy.require_plan_look
                                        else ", which the project's policy does not require")
    if look.answered:
        return "looked at, see %s" % look.path.relative_to(repo.root).as_posix()
    asked = versions.last_look(record, "plan", version)
    return "look number %d is not answered yet%s" % (look.number,
                                                     ", asked on %s" % _when(asked["at"]) if asked else "")


def _finished_workspaces(repo, record):
    """The workspaces on disk of looks that are over (handbook 4.3): those of answered parts, and
    those of rounds that a later one replaced. Never one in which a part of a latest round waits."""
    over, busy = {}, set()  # by one spelling of each folder, which may be written in several
    for what, version in dict.fromkeys((e["what"], e["version"]) for e in record if e["kind"] == "look"):
        looks = versions.looks_of(record, what, version)
        for look in looks:
            for part in look["parts"]:
                place = part.get("workspace")
                if not place:
                    continue
                if look is not looks[-1] or versions.part_answered(repo, part):
                    over.setdefault(osutil.path_key(place), place)
                else:
                    busy.add(osutil.path_key(place))
    return [place for key, place in over.items() if key not in busy and os.path.exists(place)]


def _cleanup_commands(repo, record):
    return ["orca worktree rm --worktree %s --delete-branch" % osutil.quote("path:" + place)
            for place in _finished_workspaces(repo, record)]


def _show_workspaces(repo, record):
    commands = _cleanup_commands(repo, record)
    if commands:
        print("\nworkspaces of finished looks (pass their answers on first, then remove them):")
        for command in commands:
            print("  " + command)


# --- what to do


def _git_in(folder, quote=osutil.quote):
    return "git -C " + quote(str(folder))


def _move_back(repo, outside, quote=osutil.quote):
    """The commands that undo a change from outside; the hook would refuse plain Git.

    They are chained, so that what one of them cannot do stops the rest: nothing is moved unless the
    commits are saved, nothing of the owner's is written over, and main is only moved from the commit
    the owner was told about.
    """
    move = "git -c core.hooksPath=/dev/null -C %s update-ref" % quote(str(repo.root))
    ref = quote("refs/heads/" + repo.base)
    if not _ordinary(repo):
        return ["%s --no-deref %s %s" % (move, ref, outside.was)]
    commands = []
    saved = "outside-the-door-" + outside.now[:12]
    kept = repo.branch_tip(saved)
    if kept is None or not repo.is_ancestor(outside.now, kept):  # not there yet, from an earlier try
        commands.append("%s branch %s %s" % (_git_in(repo.root, quote), saved, outside.now))
    home = repo.home()
    if home is not None:
        # Keeps what is staged or edited, or refuses; and it touches no other branch.
        commands.append("%s read-tree -m -u %s %s" % (_git_in(home, quote), outside.now, outside.was))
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


def _next_steps(repo, record, alone, fault, bad_settings, outside, left, waiting, sent_back, policy):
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
                   "in. If they are the owner's and stay: veto allow --outside --said %s (or --item <n>). If not, "
                   "the owner moves %s back, or tells you to:"
                   % (osutil.in_quotes("<the owner's exact words>"), repo.base))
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
    no_version = versions.open_version(record) is None
    if no_version and (waiting or sent_back):
        steps += _open_a_version_first(repo, record, policy)
    for back, tip in sent_back:
        branch = back["branch"]
        if tip != back["commit"]:
            steps.append("%s has changed since it was sent back. When its writer says it is done: veto merge %s"
                         % (branch, osutil.quote(branch)))
        else:
            steps.append("Give %s's reason, as printed above, to the AI that wrote it, in its old chat: %s "
                         "When that is done: veto merge %s"
                         % (branch, REASONS[back["why"]][1], osutil.quote(branch)))
    if waiting and alone:
        steps.append("%s veto merge: it tests what is waiting and lets in what passes."
                     % ("Once a version is open, run" if no_version else "Run"))
    if not steps:
        steps.append(_next_for_version(repo, record, policy))
    return steps


def _open_a_version_first(repo, record, policy):
    """What comes before anything can go in while no version is open."""
    steps = []
    release = versions.pending_release_tag(repo, record)
    if release:  # first: a new start would leave the tag unmade
        steps.append(_missing_tag(repo, release))
    new = versions.new_plans(repo, record)
    name = new[0] if new else "<version>"
    if not policy.require_plan_look and not (new and versions.latest_plan_look(repo, record, name)):
        needs = ("%s/%s.md; plan review is turned off in the project's policy, so no look is needed. An answer from "
                 "an item has to be newer than the last change of the plan." % (versions.PLANS, name))
    else:
        needs = ("%s/%s.md and an answered veto look plan %s, unless the owner says that no look is needed: --no-look."
                 % (versions.PLANS, name, name))
    steps.append("No version is open, so veto merge takes nothing in. Get the owner's yes and run veto start %s "
                 "--item <n> (or --said %s) before any veto merge. It needs %s"
                 % (name, osutil.in_quotes("<their exact words>"), needs))
    return steps


def _missing_tag(repo, release):
    """What to do about a "release" entry without its tag: veto release makes the tag only while the main
    branch is still at the released commit (release.py)."""
    version, main = release["version"], release["main"]
    if main == repo.branch_tip(repo.base):
        return ("The release of %s is on record, but its tag is not made yet. Run veto release %s, which makes it."
                % (version, version))
    return ("The release of %s is on record at %s, but its tag was never made and %s has moved since, so veto release "
            "does not make it. Tell the owner: they tag it by hand (git tag -a %s %s), or, on their yes, veto start %s "
            "opens %s again, to be released anew." % (version, main[:12], repo.base, version, main[:12], version,
                                                      version))


def _next_for_version(repo, record, policy):
    """The rows of the table below the first, for when nothing is left unfinished."""
    release = versions.pending_release_tag(repo, record)
    if release:
        return _missing_tag(repo, release)
    version = versions.open_version(record)
    return _next_while_open(repo, record, version, policy) if version else _next_to_open(repo, record, policy)


def _list_to_show(repo, record, version, policy):
    """The "preview" entry whose list the owner is to be shown now, or None. veto release takes their answer to it
    by the same rules."""
    preview = versions.last_preview(record)
    if preview is None or preview["main"] != repo.branch_tip(repo.base):
        return None
    # A list made with --no-look needs no look, unless one at the code was asked for since.
    if preview.get("no_look") and not versions.looks_of(record[record.index(preview) + 1:], "code", version):
        return preview
    # Otherwise the latest look at the code has to be answered; without one, [policy] has to not ask for one.
    look = versions.last_look(record, "code", version)
    if look is None:
        return None if policy.require_code_look else preview
    return None if versions.unanswered(repo, look) else preview


def _next_while_open(repo, record, version, policy):
    preview = _list_to_show(repo, record, version, policy)
    if preview:
        shown = "".join("\n" + ("      " + line).rstrip() for line in preview["shown"].splitlines())
        return ("Show the owner everything on the list below, which veto release %s made on %s. When they agree: "
                "veto release %s --item <n> (or --said %s)%s"
                % (version, _when(preview["at"]), version, osutil.in_quotes("<their exact words>"), shown))
    look = versions.last_look(record, "code", version)
    if look is None:
        then = ("veto look code %s" % version if policy.require_code_look else
                "veto release %s (the project's policy does not require a look at the code)" % version)
        return ("Give out the tasks of %s that are left, and let their work in with veto merge <branch>. Once all "
                "of it is in main: %s" % (version, then))
    if versions.unanswered(repo, look):
        return _wait_for("code", version)
    return ("Tell the owner every point of the advice on the code of %s, with the adviser's own text. The AI that "
            "wrote a part changes what the owner picks, then veto merge. After that: veto release %s"
            % (version, version))


def _next_to_open(repo, record, policy):
    new = versions.new_plans(repo, record)
    if not new:
        return "Write the plan of the next version: %s/<version>.md" % versions.PLANS
    version = new[0]
    look = versions.latest_plan_look(repo, record, version)
    if look is None and not policy.require_plan_look:
        return ("Plan review is turned off in the project's policy: show the owner the plan of %s (%s/%s.md) and get "
                "their yes, then veto start %s --item <n> (or --said %s). An answer from an item has to be newer than "
                "the last change of the plan."
                % (version, versions.PLANS, version, version, osutil.in_quotes("<their exact words>")))
    if look is None:
        return ("Run veto look plan %s. Only if the owner chose to skip that look: veto start %s --no-look, with "
                "--item <n> or --said %s" % (version, version, osutil.in_quotes("<their exact words>")))
    if not look.answered:
        return _wait_for("plan", version)
    return ("Tell the owner every point of the advice on the plan of %s, with the adviser's own text (%s), and "
            "change the plan as they decide. Once they agree: veto start %s --item <n> (or --said %s)"
            % (version, look.path.relative_to(repo.root).as_posix(), version, osutil.in_quotes("<their exact words>")))


def _wait_for(what, version):
    return ("Wait for the look at the %s of %s. If its adviser failed, or an hour has passed since it was asked: "
            "veto look %s %s --next" % (what, version, what, version))


def _steps_in_safe_mode(repo, outside, left):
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
    return steps


def _how_to_move_back(repo, outside):
    """The end of a step: what has to be moved aside first, and the commands."""
    text = ""
    files = _in_the_way(repo, outside)
    if files:
        text = ("\n    First ask the owner to move these aside; moving back puts files there again, and "
                "Git writes over an ignored one without a word:" + "".join("\n      " + name for name in files))
    if not osutil.WINDOWS:
        return text + "\n      " + " && \\\n      ".join(_move_back(repo, outside))
    commands = _move_back(repo, outside)
    if len(commands) == 1:
        return text + "\n      " + commands[0]
    # One line that runs as it stands in cmd.exe and in Windows PowerShell 5.1, which refuses "&&": Git runs the
    # chain itself, in its sh, as an alias that exists for this one command.
    # Git may tell the alias where the repository is, as for a submodule: each command is to go by its own -C.
    chain = "unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE; " + " && ".join(_move_back(repo, outside, _sh_quote))
    line = 'git -C %s -c "alias.veto-move-back=!%s" veto-move-back' % (osutil.quote(str(repo.root)), chain)
    return text + "\n      " + line


def _sh_quote(text):
    """`text` as one word for the sh of Git, inside a double-quoted argument of cmd.exe or PowerShell: without
    any double quote, and with a $ that PowerShell does not take for a variable."""
    if text and all(c.isalnum() or c in "_-./:+=@," for c in text):
        return text
    return "'%s'" % text.replace("'", "'\\''").replace("$", "'\\$'")


def _print_next(steps):
    print("\nnext:")
    for step in steps:
        print("  - " + step)


# --- the same for veto panel


def settings_dict(settings):
    """What veto panel shows of the settings (a config.Config). The commands are blanked of anything that
    looks like a key; the roles and rules never hold one, because config.load() refuses it."""
    def blanked(commands):
        return [leaks.blanked(command) for command in commands]

    return {"base": settings.base, "setup": blanked(settings.setup), "test": blanked(settings.test),
            "fast_test": blanked(settings.fast_test), "test_minutes": settings.test_minutes,
            "language": settings.language, "lead": settings.lead.to_dict() if settings.lead else None,
            "writers": [row.to_dict() for row in settings.writers],
            "advisers": [row.to_dict() for row in settings.advisers], "policy": settings.policy.to_dict(),
            "rules": [rule.to_dict() for rule in settings.rules]}


def snapshot(repo):
    """How things stand, as veto status says it, in a dict of JSON values, for veto panel.

    It only reads, so that a page may ask every few seconds: it writes down no move, writes no hook,
    does not try the door with Git and clears no checkout away. It also answers in safe mode, with a
    broken door, with settings that cannot be used and where veto is not installed. A part that cannot
    be read is named in "errors", and the rest is still told.
    """
    errors = []

    def part(name, read, otherwise):
        try:
            return read()
        except Exception as error:  # this is for when things are wrong: one part must not hide the others
            errors.append("%s: %s" % (name, leaks.blanked(str(error)) or type(error).__name__))
            return otherwise

    repo = part("repository", lambda: Repo(repo.root), repo)  # veto init or uninstall may have run since
    state = State(repo)
    record = part("record", lambda: [entry for entry in state.entries()
                                     if isinstance(entry, dict) and "kind" in entry], [])
    initialized = repo.base is not None
    busy = part("lock", lambda: _busy(state), False)
    safe = part("safe mode", lambda: safe_mode.current(repo), None)
    door_now, fault, outside, moved = part(
        "door", lambda: _door_now(repo, state, record, busy),
        ({"ok": False, "state": "unknown", "detail": "the door cannot be checked", "outside_commits": []},
         None, None, False))

    def settings():
        loaded, bad = _settings(repo)
        return loaded, None if loaded else leaks.blanked(bad)

    loaded, config_error = part("settings", settings, (None, "the settings cannot be read"))
    configured = part("settings", lambda: settings_dict(loaded), None) if loaded else None
    policy = loaded.policy if loaded else config.Policy()
    readable = part("settings file", lambda: _readable(repo), True)

    def main_branch():
        now = repo.branch_tip(repo.base) if initialized else None
        last = next((entry for entry in reversed(record) if entry["kind"] == "in"), None)
        return {"commit": now or "", "short": (now or "")[:12], "subject": _subject(repo, now) if now else "",
                "last_in": None if last is None else
                {**{key: last.get(key) for key in ("at", "main", "branches", "tested", "owner", "outside")},
                 "test_tier": versions.tier_of(last)}}

    main = part("main", main_branch, {"commit": "", "short": "", "subject": "", "last_in": None})

    def version_now():
        start = versions.last_start(record)
        new = versions.new_plans(repo, record)
        return {"open": start["version"] if start else None, "started_at": start["at"] if start else None,
                "new_plan": new[0] if new else None,
                "preview_ready": bool(start and initialized
                                      and _list_to_show(repo, record, start["version"], policy))}

    version = part("version", version_now,
                   {"open": None, "started_at": None, "new_plan": None, "preview_ready": False})
    looks = part("looks", lambda: _looks(repo, record), [])
    waiting, gone = part("queue", state.still_waiting, ([], []))
    queued = part("waiting", lambda: [_queued(repo, entry) for entry in waiting], [])
    withdrawn = part("withdrawn", lambda: [_queued(repo, entry) for entry in gone], [])
    # A move that is not written down yet brought the branch in all the same.
    stands = main["commit"] if moved else _recorded(record)
    back = part("sent back", lambda: _sent_back(repo, record, stands, waiting) if initialized else [], [])
    sent_back = part("sent back", lambda: [_back(repo, entry, tip) for entry, tip in back], [])

    def next_steps():
        if not initialized:
            return ["veto is not installed in this repository. Run: veto init"]
        left = None if busy else repo.left_by_merge(repo.home())  # as veto status: not while one is at work
        if safe:
            return _steps_in_safe_mode(repo, outside, left)
        return _next_steps(repo, record, not busy, fault, config_error, outside, left, waiting, back, policy)

    steps = part("next steps", next_steps, [])
    cleanup = [] if safe else part("cleanup", lambda: _cleanup_commands(repo, record), [])
    return {"initialized": initialized, "busy": busy,
            "safe_mode": None if safe is None else
            {key: getattr(safe, key) for key in ("at", "command", "error", "log", "version")},
            "door": door_now, "config_error": config_error, "config": configured, "config_readable": readable,
            "main": main,
            "version": version, "looks": looks, "waiting": queued, "withdrawn": withdrawn, "sent_back": sent_back,
            "cleanup_commands": cleanup, "next_steps": steps, "errors": errors, "repository": str(repo.root),
            "veto": vetolib.VERSION, "checked_at": timestamp()}


def _readable(repo):
    """True if the settings file is there and is TOML, so that veto panel can save into it."""
    try:
        config._read(repo)
    except Attention:
        return False
    return True


def _busy(state):
    """True while a veto command holds the lock under which the main branch moves (State.lock()). Never
    waits and, unlike State.lock(), creates nothing and clears no checkout away."""
    try:
        file = open(state.dir / "lock", "rb")
    except FileNotFoundError:
        return False
    with file:
        if not osutil.lock(file, shared=True, wait=False):  # shared: two who ask do not see each other
            return True
        osutil.unlock(file)
    return False


def _hook_problem(repo):
    """(what, a sentence) about the first place whose hook is not as it should be, or None."""
    for place in door.hook_places(repo):
        if door._in_order(place):
            continue
        if not os.path.lexists(place):
            what, said = "missing", "the hook at %s is missing" % place
        elif not door.is_ours(place):
            what, said = "foreign", "%s is a hook that is not veto's" % place
        elif not door.executable(place):
            what, said = "not_executable", "the hook at %s is not executable" % place
        else:
            what, said = "changed", "the hook at %s is not the one of this veto" % place
        if not door.can_write(repo, place):
            fix = ("veto does not write there: the owner has to copy %s there%s."
                   % (door.HOOK_SOURCE, "" if osutil.WINDOWS else " and make it executable"))
        elif what == "foreign":
            fix = "veto init --yes keeps it and calls it first."
        else:
            fix = "veto status writes it again."
        return what, "%s. %s" % (said, fix)
    return None


def _moved_outside(repo, state, was):
    """(the door.Outside that door.settle() would raise or None, True if the branch moved in a way that it
    would write down). Writes nothing, unlike settle()."""
    base, now = repo.base, repo.branch_tip(repo.base)
    if _symbolic(repo):
        return door.Outside("%s became a symbolic ref outside the door: it stood at %s and has to be an "
                            "ordinary branch there again." % (base, was), was, now), False
    if now == was:
        return None, False
    if now is None:
        return door.Outside("%s is gone: it stood at %s and has to be put back there." % (base, was),
                            was, None), False
    known = repo.rev(was) is not None  # a rewritten commit may be long gone
    forward = known and repo.is_ancestor(was, now)
    if forward and (state.approval(was, now) is not None or door._remote_has(repo, now)):
        return None, True
    commits = door._listing(repo, was, now) if known else []
    how = "moved" if forward else "was rewound or rewritten"
    return door.Outside("%s %s outside the door, from %s to %s." % (base, how, was, now), was, now, commits,
                        forward=forward), False


def _door_now(repo, state, record, busy):
    """(the "door" of snapshot(), the sentence about a hook that is not in order or None, and what
    _moved_outside() gives). The hook is read, not tried: veto status tries it."""
    if repo.base is None:
        return ({"ok": False, "state": "not_installed", "outside_commits": [],
                 "detail": "veto is not installed in this repository. Run: veto init"}, None, None, False)
    hook = _hook_problem(repo)
    problems = [hook] if hook else []
    outside, moved, note = None, False, ""
    was = _recorded(record)
    if was is None:
        problems.append(("no_record", "there is no record of where %s stood. Run: veto init" % repo.base))
    elif busy:  # a move that is under way looks like one from outside
        if repo.branch_tip(repo.base) != was:
            note = "a veto command is moving %s; it is compared with the record when that is done" % repo.base
    else:
        outside, moved = _moved_outside(repo, state, was)
        if outside:
            problems.append(("outside", str(outside)))
        elif moved:
            note = "%s moved with veto's approval and that is not written down yet; veto status does it" % repo.base
    found = {"ok": not problems, "state": problems[0][0] if problems else "unrecorded" if moved else "locked",
             "detail": " ".join([said for _, said in problems] + ([note] if note else [])),
             "outside_commits": [{"commit": commit, "short": commit[:12], "title": title}
                                 for commit, title in (outside.commits if outside else [])]}
    return found, hook[1] if hook else None, outside, moved


def _subject(repo, commit):
    found = repo.git("log", "-1", "--no-show-signature", "--format=%s", commit, ok=False)
    return found.stdout.rstrip("\n") if found.returncode == 0 else ""


def _queued(repo, entry):
    return {"branch": entry["branch"], "commit": entry["commit"], "short": entry["commit"][:12],
            "subject": _subject(repo, entry["commit"]), "at": entry["at"],
            "deleted": repo.branch_tip(entry["branch"]) is None}


def _back(repo, back, tip):
    """One "back" entry that still stands, for the "sent_back" of snapshot()."""
    reason, advice = REASONS.get(back.get("why"), (back.get("why"), ""))
    return {"branch": back["branch"], "commit": back.get("commit"), "short": (back.get("commit") or "")[:12],
            "why": back.get("why"), "reason": reason, "advice": advice,
            "detail": [str(line) for line in back.get("detail") or []], "log": back.get("log"),
            "log_tail": _log_tail(repo, back.get("log")), "at": back.get("at"), "tip": tip,
            "changed": tip != back.get("commit")}


def _log_tail(repo, log):
    """The last lines of the test output that a "back" entry names, anything that looks like a key blanked;
    [] without such a file. Only a .log file in .shared_agent/logs is read, where the entry says or by its
    name there."""
    if not isinstance(log, str) or not log.endswith(".log"):
        return []
    folder = repo.root / ".shared_agent" / "logs"
    for path in (repo.root / log, folder / Path(log).name):
        # Not one outside the folder, also through a link; no pipe or device, which reading would hang on.
        if osutil.is_within(path, folder) and path.is_file():
            return [leaks.blanked(line) for line in log_tail(path)]
    return []


def _looks(repo, record):
    """The latest looks that count now: those of the open version, or else those at the new plans."""

    def summary(look):
        parts = [{"feature": part.get("feature"), "agent": part.get("agent"), "model": part.get("model"),
                  "mode": part.get("mode"), "effort": part.get("effort"),
                  "answered": versions.part_answered(repo, part), "answer_file": part.get("answer_file")}
                 for part in look["parts"]]
        return {"what": look["what"], "version": look["version"], "at": look.get("at"),
                "answered": all(part["answered"] for part in parts), "parts": parts}

    opened = versions.open_version(record)
    if opened:
        found = (versions.last_look(record, what, opened) for what in ("plan", "code"))
        return [summary(look) for look in found if look]
    found = []
    for version in versions.new_plans(repo, record):
        latest = versions.latest_plan_look(repo, record, version)
        if latest is None:
            continue
        asked = versions.last_look(record, "plan", version)
        entry = summary(asked) if asked else {"what": "plan", "version": version, "at": None, "parts": []}
        if not entry["parts"]:  # advice that was saved by hand
            entry["parts"] = [{"feature": None, "agent": None, "model": None, "mode": None, "effort": None,
                               "answered": latest.answered,
                               "answer_file": latest.path.relative_to(repo.root).as_posix()}]
        entry["answered"] = latest.answered
        found.append(entry)
    return found
