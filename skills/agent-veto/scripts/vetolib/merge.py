"""veto merge: test the waiting branches as one batch and let in the good ones (handbook 4.1).

Nothing is taken in while no version is open (handbook 4.4). veto release tests with what is public
here: run_tests, stoppable, stop_if, kill_group and log_tail.

Everything is imported here at the top: a batch may bring in a new veto while this one runs.
"""

import contextlib
import fnmatch
import os
import signal
import subprocess
import time
from typing import NamedTuple

from vetolib import config, door, leaks, osutil, proc, safe_mode, versions
from vetolib.proc import kill_group
from vetolib.repo import IN_TEMPORARY, Attention
from vetolib.state import State, timestamp

TAIL_LINES = 30
POLL = 0.02  # seconds between two looks at a running test command
# SIGBREAK, on Windows only, is Ctrl-Break and what stops a whole group of processes there.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, *([signal.SIGBREAK] if hasattr(signal, "SIGBREAK") else []))
# why -> (what the result line says, what the author has to do)
REASONS = {
    "missing": ("no such branch", "Check the name of the branch and hand it in again."),
    "uncommitted": ("uncommitted files", "Commit these files in the workspace of the branch, or list them in "
                    ".gitignore, then hand it in again."),
    "secret": ("looks like a secret", "Rewrite the branch so that none of its commits holds it (removing it in "
               "a later commit is not enough), then hand it in again. A made-up key for a test belongs in a "
               "file that secrets_ok lists."),
    "conflict": ("conflict with the main branch", "Merge the main branch into the branch, resolve these "
                 "files, then hand it in again."),
    "tests": ("tests failed", "Merge the main branch into the branch, make the tests pass, then hand it in "
              "again."),
    "collision": ("files that differ only in the case of their names", "This computer can hold only one file of "
                  "each such pair, so what the tests see is not all of it. Rename one of each in the branch, then "
                  "hand it in again."),
    "withdrawn": ("withdrawn, its branch was deleted", "Nothing to fix. If it is still wanted, make the "
                  "branch again at that commit and hand it in."),
}
# A change of one of these needs a test run whatever docs_globs says: it can change what runs, or what an AI is
# told. In small letters; "*" stands for any text, "/" included.
NOT_DOCS = ("skill.md", "*/skill.md", "agents.md", "*/agents.md", "claude.md", "*/claude.md", "prompts/*",
            "*/prompts/*", ".github/*", "skills/*/scripts/*", "skills/*/hooks/*", "*.py", "*.sh", "*.toml", "*.yml",
            "*.yaml", "*.json", "*.cmd", "*.bat", "*.ps1")
# The other way to be withdrawn, under the same "why" in the record.
GONE = ("withdrawn, its commit is not in the repository any more",
        "Nothing to fix. If it is still wanted, make the change again and hand it in.")


def _reason(repo, back):
    if back["why"] == "withdrawn" and repo.rev(back["commit"]) is None:
        return GONE
    return REASONS[back["why"]]


class Run(NamedTuple):
    """One full test run. note: a sentence about a run that was stopped, or None."""

    passed: bool
    log: str
    note: "str | None" = None


def run(repo, args):
    state = State(repo)
    _require_open_version(state, "nothing was queued")
    # What this command answers for: (branch, commit, when it was handed in, its record if it was
    # refused right away).
    if args.branches:
        mine = [_hand_in(repo, state, branch) for branch in dict.fromkeys(args.branches)]
    else:
        mine = [(entry["branch"], entry["commit"], entry["at"], None) for entry in state.waiting()]
    seen = {}  # the drafts that our rounds looked at, whoever handed them in: (branch, commit) -> when
    try:
        with state.lock(), safe_mode.shut_on_fault(repo, "merge"):
            while True:
                safe_mode.require_none(repo)  # another command may have entered it while this one waited
                door.settle(repo, state)  # before every round: main may have been moved meanwhile
                waiting = state.waiting()
                if not waiting:
                    break
                _require_open_version(state, "what is waiting stays in the queue")  # it may be released by now
                settings = config.load(repo)  # anew: what a change has to pass may have changed meanwhile
                seen.update({(entry["branch"], entry["commit"]): entry["at"] for entry in waiting})
                with stoppable() as told:
                    _round(repo, state, settings, waiting, told)
    except (Attention, KeyboardInterrupt) as stopped:
        _report(repo, state, mine, seen)  # what was settled before the stop still has to be told
        if isinstance(stopped, KeyboardInterrupt):
            raise Attention("stopped before it was done; what is not listed as settled stays in the queue. "
                            "Run veto merge again.") from None
        raise
    return _report(repo, state, mine, seen)


def _require_open_version(state, kept):
    """Raise Attention if no version is open. `kept`: what became of the changes."""
    if versions.open_version(state.entries()) is None:
        raise Attention("no version is open, so veto merge takes nothing in: %s. When the owner agrees to a "
                        "plan, veto start <version> opens it. The owner's own change can go in at any time, with "
                        "veto allow." % kept)


# --- handing in


def _hand_in(repo, state, branch):
    """Queue what `branch` stands at, unless that can be refused at once. Needs no lock."""
    commit = repo.branch_tip(branch)
    if commit is None:
        return branch, None, None, _send_back(state, branch, None, "missing")
    files = _uncommitted(repo, branch)
    if files:
        return branch, commit, None, _send_back(state, branch, commit, "uncommitted", files)
    return branch, commit, state.hand_in(branch, commit)["at"], None


def _uncommitted(repo, branch):
    """The files that are not committed in the worktrees of `branch`, new ones included."""
    files = []
    for worktree in repo.worktrees():
        if not repo.same_branch(worktree.branch, branch):
            continue
        if not worktree.exists:
            print("Warning: the workspace of %s at %s is not there, so files that are not committed there "
                  "could not be checked." % (branch, worktree.path), flush=True)
            continue
        fields = iter(repo.git("--no-optional-locks", "status", "--porcelain", "-z", "--untracked-files=normal",
                               cwd=worktree.path).split("\0"))
        for field in fields:
            if field:
                files.append(field[3:])
                if "R" in field[:2] or "C" in field[:2]:
                    next(fields, None)  # the name it had before
    return files


def _send_back(state, branch, commit, why, detail=(), log=None):
    return state.append("back", branch=branch, commit=commit, why=why, detail=list(detail), log=log)


def _refuse(state, entry, why, detail=(), log=None):
    """Send a queued draft back. The record comes first: a cut in between repeats nothing."""
    _send_back(state, entry["branch"], entry["commit"], why, detail, log)
    state.drop(entry)


# --- one round: check, combine, test, let in


def _round(repo, state, settings, waiting, told):
    """Settle at least one of the waiting drafts. Call while holding state.lock()."""
    base = repo.branch_tip(repo.base)
    answered = {(e["branch"], e["commit"]): e["at"] for e in state.entries() if e["kind"] == "back"}
    ready = []
    for entry in waiting:
        judged = answered.get((entry["branch"], entry["commit"]), "") > entry["at"]
        if not judged and repo.rev(entry["commit"]) is None:
            _refuse(state, entry, "withdrawn", ["commit " + entry["commit"]])
            continue
        if judged or repo.is_ancestor(entry["commit"], base):
            state.drop(entry)  # settled already: an earlier run stopped before clearing it
            continue
        if repo.branch_tip(entry["branch"]) is None:
            _refuse(state, entry, "withdrawn",
                    ["git branch %s %s" % (osutil.quote(entry["branch"]), entry["commit"])])
            continue
        found = leaks.find(repo, base, entry["commit"], settings.secrets_ok)
        if found:
            _refuse(state, entry, "secret", [
                "%s %s%s %s" % (leak.commit[:12], leak.path, "" if leak.line is None else ":%d" % leak.line,
                                leak.kind) for leak in found])
        else:
            ready.append(entry)
    if not ready:
        return
    batch, heads = _combine(repo, state, base, ready)
    if not batch:
        return
    _check_room(repo, base, heads[-1])
    tier = _tier(repo, settings, base, heads[-1])
    if tier in ("fast", "full"):
        _test_and_let_in(repo, state, settings, batch, heads, told, tier)
    else:
        if tier == "docs":
            print("Only documentation changed, so no test is run: %s" % _names(batch), flush=True)
        else:
            print("No test command is configured; letting in without a test run: %s" % _names(batch), flush=True)
        stop_if(told)
        _let_in(repo, state, heads, batch, tier)


def _tier(repo, settings, base, head):
    """What is run for the batch that takes `base` to `head`: "none", "docs" (nothing), "fast" or "full"."""
    if not settings.test:
        return "none"
    if settings.policy.skip_tests_for_docs and _only_docs(repo, settings, base, head):
        return "docs"
    return "fast" if settings.policy.use_fast_test_on_merge and settings.fast_test else "full"


def _only_docs(repo, settings, base, head):
    """True if all that differs between `base` and `head` is documentation: files that docs_globs names and none
    of NOT_DOCS, none of them one that runs, a link or a submodule, before or after."""
    fields = repo.git("diff", "--raw", "--no-renames", "--ignore-submodules=none", "-z", base, head).split("\0")
    changed = list(zip(fields[::2], fields[1::2]))  # ":<old mode> <new mode> ...", then the path
    for info, path in changed:
        if not set(info.removeprefix(":").split(" ")[:2]) <= {"000000", "100644"}:
            return False
        if not config.matches(path, settings.docs_globs) \
                or any(fnmatch.fnmatchcase(path.casefold(), pattern) for pattern in NOT_DOCS):
            return False
    return bool(changed)


def _combine(repo, state, base, ready):
    """Merge the drafts one after another on top of `base`.

    Returns (batch, heads): the drafts that merged, and the commits, so that heads[n] holds
    `base` and the first n of the batch. One that conflicts with main itself is sent back; one
    that conflicts with an earlier one stays in the queue, as that one may yet be sent back.
    """
    batch, heads = [], [base]
    with state.temporary_checkout(base, "merge") as checkout:
        for entry in ready:
            why, files = "conflict", repo.combine(checkout, entry["branch"], entry["commit"])
            if not files:
                head = repo.git(*IN_TEMPORARY, "rev-parse", "HEAD", cwd=checkout)
                why, files = "collision", _collisions(repo, head) if repo.ignorecase else []
                if files:  # take it back out; checkout-index writes again what the file of its twin replaced
                    repo.git(*IN_TEMPORARY, "reset", "--quiet", "--hard", heads[-1], cwd=checkout)
                    repo.git(*IN_TEMPORARY, "checkout-index", "--all", "--force", cwd=checkout)
            if not files:
                batch.append(entry)
                heads.append(head)
            elif not batch:
                _refuse(state, entry, why, files)
    return batch, heads


def _collisions(repo, commit):
    """A sentence for each group of names in `commit` that differ only in case, of two files, or of a file and a
    folder: where case does not count, a checkout holds one of them only."""
    spellings = {}  # casefolded name -> {name: True if it is a file}
    for path in repo.git("ls-tree", "-r", "--name-only", "-z", commit).split("\0"):
        parts = path.split("/") if path else []
        for length in range(1, len(parts) + 1):
            name = "/".join(parts[:length])
            spellings.setdefault(name.casefold(), {})[name] = length == len(parts)
    return ["%s differ only in case" % " and ".join(sorted(names)) for names in spellings.values()
            if len(names) > 1 and any(names.values())]


def _check_room(repo, old, new):
    """Stop before the tests if the checkout of main could not take `new`. Moves nothing."""
    home = repo.home()
    if home is None:
        return
    if not (home / ".git").exists():
        raise Attention("%s is checked out at %s, which is not there. Reconnect it, or remove that worktree; "
                        "the queue stays." % (repo.base, home))
    # A file that was only touched would pass for an edited one without this.
    repo.git("update-index", "-q", "--refresh", cwd=home, ok=False)
    done = repo.git("-c", "core.quotePath=false", "read-tree", "-n", "-m", "-u", old, new, cwd=home, ok=False)
    if done.returncode:
        raise Attention(
            "the checkout of %s at %s cannot take the new commits, so nothing was tested or moved and the "
            "queue stays. Git says:\n%s\n%s Then run veto merge again."
            % (repo.base, home, done.stderr.strip(), _how_to_clear(repo, home, old)))


def _how_to_clear(repo, home, main):
    """What to do about the files in the way in the checkout `home`. `main` is where main stands."""
    left = repo.left_by_merge(home)
    if left:
        name, commit = left
        return ("The index there holds exactly what %s does at %s: a git merge or git pull that the door "
                "refused left it there. This puts the checkout back:\n    git -C %s read-tree -m -u %s %s\n"
                % (name, commit[:12], osutil.quote(str(home)), commit, main))
    return ("The files may be left over from a git merge or git pull that the door refused. Clear those away "
            "first, before anything is let in: there, run git merge --abort, or, when Git says there is no "
            "merge to abort, git read-tree -m -u <to> <from> with the two commits that the door printed "
            "(<from> is where %s stands, %s). Use only the two commits that the door printed: if you cannot "
            "find them, touch nothing and ask the owner. If Git names files of the owner's own, the owner has "
            "to let them in (veto allow) or move them away." % (repo.base, main))


def _test_and_let_in(repo, state, settings, batch, heads, told, tier):
    """Test the whole batch. If it fails, halve until one draft is found that breaks what passed. Every run of
    the search uses the commands of the first one, also for a part that holds only documentation."""
    commands = settings.setup + (settings.fast_test if tier == "fast" else settings.test)

    def test(number):
        print("Testing %s%s ..." % (_names(batch[:number]) or "%s itself" % repo.base,
                                    " with the fast test" if tier == "fast" else ""), flush=True)
        result = run_tests(repo, state, settings, heads[number], told, commands)
        stop_if(told)  # nothing is let in or sent back after that
        return result

    failed = test(len(batch))
    if failed.passed:
        _let_in(repo, state, heads, batch, tier, settings)
        return
    passing, failing = 0, len(batch)  # heads[passing] passes or is main; heads[failing] fails
    while failing - passing > 1:
        middle = (passing + failing) // 2
        result = test(middle)
        if result.passed:
            passing = middle
        else:
            failing, failed = middle, result
    if passing:
        _let_in(repo, state, heads, batch[:passing], tier, settings)
    else:
        # Nothing has passed since the failure: is it the change, or is it this computer?
        alone = test(0)
        if not alone.passed:
            raise Attention(
                "the tests fail on %s itself, so no change is to blame and the queue stays. Repair %s or "
                "what the tests need, then run veto merge again. If one of the waiting branches is the "
                "repair, the owner can let it in first: veto allow <branch>.\n%sTest output: %s\n%s"
                % (repo.base, repo.base, alone.note + "\n" if alone.note else "", alone.log,
                   "\n".join(log_tail(alone.log))))
    _refuse(state, batch[failing - 1], "tests", [failed.note] if failed.note else [], failed.log)


def _let_in(repo, state, heads, batch, tier, settings=None):
    """Move main from heads[0] to what holds all of `batch`, which is the front of the batch, and passed what
    `tier` says. `settings` gives the commands of a full test run."""
    door.land(repo, state, heads[0], heads[len(batch)], [entry["branch"] for entry in batch], tier != "none",
              tier=tier, sig=config.test_sig(settings) if tier == "full" else None)
    for entry in batch:
        state.drop(entry)


def _names(entries):
    return ", ".join(entry["branch"] for entry in entries)


# --- the test run


@contextlib.contextmanager
def stoppable():
    """While this lasts, Ctrl-C and SIGTERM are only noted, in the list it gives.

    An exception raised by the signal itself could cut in between any two steps: between starting
    a process and writing it down, or in the middle of clearing up. So the work looks at the list
    where it can stop cleanly (stop_if), and whatever was noted is raised as KeyboardInterrupt at
    the end. Signals are not masked: the test commands would inherit that. For the main thread only.
    """
    told = []
    before = {number: signal.signal(number, lambda number, frame: told.append(number))
              for number in STOP_SIGNALS}
    try:
        yield told
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
        stop_if(told)


def stop_if(told):
    """Raise KeyboardInterrupt if stoppable() noted a signal in the list `told`."""
    if told:
        raise KeyboardInterrupt


def _shell_commands(commands):
    """`commands` as the shell gets them. Raises Attention for one that it cannot take."""
    try:
        return [proc.shell_command(command) for command in commands]
    except ValueError as error:
        raise Attention("a command of setup, test or fast_test in %s cannot be run: %s"
                        % (config.PATH, error)) from None


def run_tests(repo, state, settings, commit, told, commands=None):
    """One test run of `commit` on a fresh temporary checkout: `commands`, or `setup` and then `test`.

    Each command runs in a shell (sh; cmd.exe on Windows) at the top of the checkout, without the GIT_
    variables, without the variables that hold the keys of the advisers (what is tested is not trusted
    with them) and without input, in a process group of its own; all of them together have
    settings.test_minutes. Their environment is as proc.for_the_project() makes it. Whatever they started is
    stopped when the run is over. All output goes to a new log in .shared_agent/logs, which ends up as UTF-8.

    Call while holding state.lock(): the checkout is written down as one of veto merge's, which the
    next holder of the lock clears away if a cut leaves it behind.

    Args:
        settings: what config.load() gives.
        told: the list that stoppable() gives.
        commands: what to run instead of the full test, as merge does with fast_test.

    Returns:
        A Run.

    Raises:
        KeyboardInterrupt: a signal was noted in `told`.
    """
    commands = _shell_commands(settings.setup + settings.test if commands is None else commands)
    folder = repo.root / ".shared_agent" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / ("%s-%s.log" % (timestamp().replace(":", ""), commit[:12]))
    env = osutil.without({name: value for name, value in os.environ.items() if not name.startswith("GIT_")},
                         config.key_variables(settings))
    try:
        with open(log, "ab") as output, state.temporary_checkout(commit, "merge") as checkout:
            env = proc.for_the_project(env, checkout, repo.root)
            started = []
            try:
                deadline = time.monotonic() + settings.test_minutes * 60
                for command in commands:
                    stop_if(told)
                    output.write(("$ %s\n" % command).encode())
                    output.flush()
                    # A group of its own, so that everything the command starts can be stopped with it.
                    process = proc.popen(command, contained=True, shell=True, cwd=checkout, env=env,
                                         stdin=subprocess.DEVNULL, stdout=output, stderr=output)
                    started.append(process)
                    while process.poll() is None and time.monotonic() < deadline:
                        stop_if(told)
                        time.sleep(POLL)
                    code = process.poll()
                    if code is None:
                        note = "The tests were stopped after %g minutes (test_minutes), while running: %s" % (
                            settings.test_minutes, command)
                        output.write(("\nveto: %s\n" % note).encode())
                        return Run(False, str(log), note)
                    if code:
                        output.write(("\nveto: the command ended with %d\n" % code).encode())
                        return Run(False, str(log))
                return Run(True, str(log))
            finally:
                for process in started:  # only now: what setup started may be what the tests need
                    kill_group(process)
    finally:
        with contextlib.suppress(OSError):  # a log that stays as it is, is still a log
            osutil.utf8_file(log)


def log_tail(path):
    """The last TAIL_LINES lines of the log `path`, without reading all of it. A log that cannot be
    read gives one line that says so."""
    try:
        with open(path, "rb") as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - 65536))
            return [osutil.readable(line) for line in file.read().splitlines()[-TAIL_LINES:]]
    except OSError as error:
        return ["(the log cannot be read: %s)" % error]


# --- the report


def _how_it_is_in(repo, record, commit):
    """"in", with what was not run for it, if `commit` is in main, else None.

    Main as far as the record goes: what somebody moved there outside the door is not "in", and
    the branch may even be gone.
    """
    words = None
    for entry in reversed(record):
        if entry["kind"] in ("init", "in"):
            if repo.git("merge-base", "--is-ancestor", commit, entry["main"], ok=False).returncode:
                break
            # The oldest move that has it brought it in. "init": it was there before veto.
            tier = versions.tier_of({"tested": True, **entry})  # an "init" entry says neither
            words = {"fast": "in, passed fast tests (full tests not run on this commit yet)",
                     "docs": "in, tests skipped for docs-only change (full tests not run on this commit yet)",
                     "none": "in, not tested"}.get(tier, "in")
    return words


def _outcome(repo, state, record, branch, commit, since):
    """What became of one draft: (the words for it, its "back" record if it was sent back).

    `since` is when it was handed in: what was said about it before that was about another time.
    """
    words = commit and _how_it_is_in(repo, record, commit)
    if words:
        return words, None
    for entry in reversed(record):
        if (entry["kind"] == "back" and (entry["branch"], entry["commit"]) == (branch, commit)
                and entry["at"] > since):
            return "sent back: " + _reason(repo, entry)[0], entry
    if any((e["branch"], e["commit"]) == (branch, commit) for e in state.waiting()):
        return "still waiting in the queue", None
    return "not judged: a newer draft of this branch replaced it", None


def _report(repo, state, mine, seen):
    """Print the results, the reasons of those sent back last. Returns the exit code."""
    record = state.entries()
    sent_back = []
    for branch, commit, since, refused in mine:
        if refused:  # also when the commit is in main: what was to be handed in is not committed
            words, back = "sent back: " + REASONS[refused["why"]][0], refused
        else:
            words, back = _outcome(repo, state, record, branch, commit, since)
        print("%s: %s" % (branch, words))
        if back:
            sent_back.append(back)
    answered_for = {(branch, commit) for branch, commit, _, _ in mine}
    others = ["%s (%s)" % (branch, _outcome(repo, state, record, branch, commit, since)[0])
              for (branch, commit), since in seen.items() if (branch, commit) not in answered_for]
    if others:
        print("Also handled, handed in by others: %s" % ", ".join(others))
    if not mine and not seen:
        print("Nothing is waiting.")
    for back in sent_back:
        word, advice = _reason(repo, back)
        at = " at %s" % back["commit"][:12] if back["commit"] else ""
        print("\n--- %s%s was sent back: %s ---\n%s" % (back["branch"], at, word, advice))
        for line in back["detail"]:
            print("  " + line)
        if back["log"]:
            print("Test output: %s\nIts last lines:" % back["log"])
            for line in log_tail(back["log"]):
                print("  " + line)
    return 1 if sent_back else 0
