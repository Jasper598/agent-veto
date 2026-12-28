"""veto look (handbook 4.3): another AI looks at the plan or the code of a version.

What an adviser gets is prompts/plan.md or code.md with every blank filled in by this script and
nothing added, saved as .shared_agent/looks/<version>/<name>-<N>.task.md, where <name> is "plan",
"code" or "code-<feature>". Its answer is <name>-<N>.md beside it, written to <name>-<N>.md.part
first, so that half an answer never counts. Inside Orca every part gets a workspace of its own in the
sidebar, and veto returns once they are started. Elsewhere the CLIs run in a throwaway clone of the
repository, all at the same time, and veto returns when they are done.

It takes no lock and does not compare the main branch with the record, so it works at once while a
batch is being tested. veto.py has checked the door before (door.check).
"""

import codecs
import contextlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import NamedTuple

from vetolib import config, safe_mode, versions
from vetolib.merge import kill_group, stop_if, stoppable
from vetolib.repo import IN_TEMPORARY, Attention
from vetolib.state import State

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"
GUARD = 3600  # seconds in which the same content is not asked about twice
TIMEOUT = 3600  # seconds that the CLIs of one look have, when they run here
ORCA_WAITS = 600  # seconds for Orca to start one adviser
POLL = 0.05  # seconds between two looks at the running CLIs
# What {answer_to} stands for inside Orca, where the adviser writes the file itself.
ANSWER_TO = "Write your whole answer to the file %s.part, then rename it to %s, and finish with one line."
_ANSWER_TO = re.compile(re.escape(ANSWER_TO).replace("%s", ".*"))
_BLANK = re.compile(r"\{([a-z_]+)\}")
_ASKED_PLAN = re.compile(r"^<<<PLAN ([0-9a-f]+)\n(.*?)\nPLAN \1>>>$", re.MULTILINE | re.DOTALL)
# What belongs to the session that runs veto. Logins and settings stay: HOME, PATH, ANTHROPIC_*, XDG_*,
# CLAUDE_CONFIG_DIR, and the CLAUDE_CODE_ variables of a token, a provider or a certificate.
_SESSION = re.compile(r"CLAUDECODE|CLAUDE_PID|CLAUDE_EFFORT|CLAUDE_AGENT_SDK_VERSION|ORCA_.*|"
                      r"CLAUDE_CODE_(?!OAUTH_|USE_|SKIP_|CLIENT_|CERT_).*")


class Question(NamedTuple):
    """One part of a look that is still to be asked: of which feature and adviser, and its task."""

    feature: "str | None"
    branches: list
    adviser: config.Agent
    task: Callable  # task(what {answer_to} stands for) is the text of the task file


class Started(NamedTuple):
    """What Orca said about one adviser that it was asked to start."""

    dispatch: "str | None"
    workspaces: list  # the folders it made for it, the worker's own first
    problem: "str | None"  # what it said, when it did not start it


def run(repo, args):
    safe_mode.require_none(repo)
    settings = config.load(repo)  # raises, too, when there is no adviser
    state = State(repo)
    record = state.entries()
    what = args.what
    version = versions.require_name(repo, args.version)
    plan = versions.plan(repo, version)  # there is one, and something is in it
    released = versions.tagged(repo, version)
    if released:
        raise Attention("there is a tag %s already, at %s: a version with that name is released and is not "
                        "looked at any more." % (version, released[:12]))
    if args.feature and (what == "plan" or args.next):
        raise Attention("--feature splits a new look at the code: leave it out for the plan, and with --next, "
                        "which asks about the features of the last look again.")
    if what == "code":
        opened = versions.open_version(record)
        if opened != version:
            raise Attention("veto look code looks at the version that is open, and %s. When the owner agrees to "
                            "the plan, veto start %s opens it."
                            % ("%s is open, not %s" % (opened, version) if opened else "none is", version))
        _warn_waiting(state)
    last = versions.last_look(record, what, version)
    if args.next:
        main, since, questions = _asked_again(repo, settings, what, version, last)
    else:
        main, since, questions = _asked_anew(repo, settings, record, args, version, plan, last)
    look = {"what": what, "version": version, "main": main, "since": since}
    orca = _orca_repo(repo)
    try:
        if orca is None:
            _run_here(repo, state, look, questions)
        else:
            _start_in_orca(repo, state, orca, look, questions, args.name)
    except KeyboardInterrupt:
        raise Attention("stopped before it was done. What ran here is stopped and removed, answers that came in "
                        "stay, and what Orca had started goes on. Run veto look %s %s again, and add --next if it "
                        "says that this was asked already." % (what, version)) from None
    return 0


# --- what is asked


def _asked_anew(repo, settings, record, args, version, plan, last):
    """(main, since, questions) of a new look, filled in from what stands now. Writes nothing."""
    what = args.what
    features = _features(args.feature)
    main = repo.branch_tip(repo.base)
    if main is None:
        raise Attention("there is no branch %s" % repo.base)
    since, came = None, []
    if what == "code":
        name, since = versions.since(repo, record)
        if repo.git("rev-list", "--count", "%s..%s" % (since, main)) == "0":
            raise Attention("nothing new is on %s since %s, so there is no code to look at."
                            % (repo.base, name or "veto was installed"))
        came = versions.came_in(repo, record, since, main)
    if features:
        _every_branch_in_one(features, came, since)
    _do_not_ask_twice(repo, what, version, plan, main, last)

    values = {"version": version, "plan": plan, "language": settings.language}
    if what == "code":
        values.update({
            "from": since, "to": main,
            "merged": "\n".join("- " + commit["raw_title"] for commit in came),
            "tests": _tests(settings, record, main),
            "old_tests": _old_tests(repo, since, main, settings.generated),
            "allowed": _allowed(versions.untested(repo, record, since)),
            "files": "", "generated": ", ".join(settings.generated) or "none"})
    template = (PROMPTS / (what + ".md")).read_text(encoding="utf-8")
    adviser = settings.advisers[0]
    if not features:
        return main, since, [Question(None, [], adviser, partial(_fill, template, values))]
    changed = {commit["commit"]: _changed(repo, commit["commit"]) for commit in came}
    # What came in with no branch, as the owner's own changes do, belongs to every feature.
    shared = set().union(*(changed[commit["commit"]] for commit in came if commit["branch"] is None))
    questions = []
    for feature, branches in features:
        files = shared.union(*(changed[commit["commit"]] for commit in came if commit["branch"] in branches))
        listed = ", ".join(_one_line(path) for path in sorted(files) if not config.matches(path, settings.generated))
        filled = {**values, "files": ". Look only at these files: " + (listed or "none")}
        questions.append(Question(feature, branches, adviser, partial(_fill, template, filled)))
    return main, since, questions


def _asked_again(repo, settings, what, version, last):
    """(main, since, questions) for --next. What was answered is carried over as it is; the rest goes
    to the next adviser with the very material it was asked with."""
    if last is None:
        raise Attention("nobody was asked about the %s of %s yet, so there is nothing to ask again: leave out "
                        "--next." % (what, version))
    if not versions.unanswered(repo, last):
        raise Attention("the last look at the %s of %s is answered, so there is nothing to ask again: leave out "
                        "--next." % (what, version))
    questions = []
    for part in last["parts"]:
        if versions.part_answered(repo, part):
            questions.append(part)
        else:
            questions.append(Question(part["feature"], part["branches"], _next_adviser(settings.advisers, part),
                                      partial(_with_answer_to, _before_answer_to(repo, part["task_file"]))))
    return last["main"], last["since"], questions


def _next_adviser(advisers, part):
    """The adviser after the one of `part` in the settings, from the top again after the last."""
    asked = config.Agent(part["agent"], part["model"], part["effort"])
    return advisers[(advisers.index(asked) + 1) % len(advisers)] if asked in advisers else advisers[0]


def _warn_waiting(state):
    waiting, _ = state.still_waiting()
    if waiting:
        print("Warning: these have not gone in yet, so this look does not see them: %s. veto merge lets them in."
              % ", ".join(entry["branch"] for entry in waiting), flush=True)


def _do_not_ask_twice(repo, what, version, plan, main, last):
    """Raise Attention if this very content was asked about within GUARD and is not all answered."""
    if last is None or not versions.unanswered(repo, last):
        return
    age = time.time() - datetime.fromisoformat(last["at"]).timestamp()
    if abs(age) >= GUARD:  # a clock that was set back further than that must not block for good
        return
    changed = _asked_plan(repo, last) != plan if what == "plan" else last["main"] != main
    if changed:
        return
    raise Attention("the %s of %s was asked about %d minutes ago and has not changed since, and %d of %d answers "
                    "are not in yet. Wait for them. If an adviser failed, or takes more than an hour, veto look "
                    "%s %s --next asks the next one." % (what, version, max(0, age) // 60,
                                                         len(versions.unanswered(repo, last)), len(last["parts"]),
                                                         what, version))


def _asked_plan(repo, look):
    """The plan that `look`, a look at a plan, was asked about, or None if its task cannot be read."""
    try:
        found = _ASKED_PLAN.search(_read_task(repo, look["parts"][0]["task_file"]))
    except (OSError, UnicodeDecodeError):
        return None
    return found[2] if found else None


def _read_task(repo, name):
    with open(repo.root / name, encoding="utf-8", newline="") as file:  # as written, byte for byte
        return file.read()


def _before_answer_to(repo, name):
    """The saved task `name` up to its last line, which is what {answer_to} stood for."""
    try:
        task = _read_task(repo, name)
    except (OSError, UnicodeDecodeError) as error:
        raise Attention("--next asks with the saved task %s, which cannot be read: %s" % (name, error)) from None
    head, _, last = task.removesuffix("\n").rpartition("\n")
    if last and not _ANSWER_TO.fullmatch(last):
        raise Attention("--next asks with the saved task %s, but it does not end as veto wrote it." % name)
    return head + "\n"


def _with_answer_to(head, answer_to):
    return head + answer_to + "\n"


# --- what is filled in


def _fill(template, values, answer_to):
    """`template` with every {name} replaced, in one pass: a {...} in what is put in stays as it is."""
    values = {**values, "answer_to": answer_to}
    if "{nonce}" in template:  # marks where the plan begins and ends: nothing filled in may hold it
        nonce = secrets.token_hex(8)
        while any(nonce in value for value in values.values()):
            nonce = secrets.token_hex(8)
        values["nonce"] = nonce
    return _BLANK.sub(lambda found: values[found[1]], template)


def _tests(settings, record, main):
    """What veto knows about a test run of exactly `main`. Never "passed" unless it did."""
    if not settings.test:
        return "not run: this project has no test command, so nothing was tested"
    at = versions.tested_at(record, main)
    if at:
        return "passed (%s)" % at
    entered = next((e for e in reversed(record) if e.get("kind") == "in" and e.get("main") == main), None)
    if entered is None:
        why = "veto has no record of a test run of it"
    elif entered.get("owner") is None:
        why = "the last change came in without a test run"
    else:
        why = "the last change came in without a test run, on the owner's word"
    return "not run on exactly this content yet: " + why


def _old_tests(repo, since, main, generated):
    """The test files that were there at `since` and have been changed or deleted."""
    fields = repo.git("diff-tree", "-r", "--no-renames", "--name-status", "-z", since, main).split("\0")
    found = ["%s (%s)" % (_one_line(path), "deleted" if status == "D" else "changed")
             for status, path in zip(fields[::2], fields[1::2])
             if status in ("M", "D", "T") and re.search("test|spec", path, re.IGNORECASE)
             and not config.matches(path, generated)]
    return ", ".join(found) or "none"


def _allowed(entries):
    """One line for each "in" entry that came in without a test run, with the owner's words."""
    lines = []
    for entry in entries:
        if entry.get("branches"):
            brought = "branch " + ", ".join(entry["branches"])
        elif entry.get("outside"):
            brought = "commits from outside the door"
        else:
            brought = "the owner's own change"
        words = entry.get("owner")
        said = "no words of the owner are on record" if words is None else 'the owner said: "%s"' % words
        lines.append("\n  - %s (%s): %s" % (entry["main"][:12], brought, said))
    return "".join(lines) or "none"


def _changed(repo, commit):
    """The files that a commit on the main branch brought in, compared with the one before it."""
    out = repo.git("diff-tree", "-r", "--no-renames", "--name-only", "-z", commit + "^1", commit)
    return {path for path in out.split("\0") if path}


def _one_line(path):
    """A file name as it is, but for control characters and bytes that are not UTF-8, escaped."""
    return "".join(c if unicodedata.category(c) not in ("Cc", "Cs") else "\\x%02x" % (ord(c) & 0xff) for c in path)


# --- features


def _features(texts):
    """[(name, branches)] of the --feature options. Refuses what could not be saved or told apart."""
    found, files = [], {}  # files: what a file name is made of -> the feature
    for text in texts:
        name, equals, listed = text.partition("=")
        if "/" in name or any(unicodedata.category(c) in ("Cc", "Cs") for c in name):
            raise Attention('the name of a feature cannot hold "/" or control characters: %r' % name)
        name = name.strip()
        branches = list(dict.fromkeys(filter(None, (branch.strip() for branch in listed.split(",")))))
        if not (equals and name and branches):
            raise Attention("--feature takes '<name>=<branch>,<branch>', and %r is not that." % text)
        if len(_slug(name).encode()) > 100:
            raise Attention("the name of the feature %r is too long to be part of a file name." % name)
        same = unicodedata.normalize("NFC", _slug(name)).casefold()  # one file on a disk that ignores case
        if same in files:
            raise Attention("the features %r and %r would be saved under one file name. Give them names that "
                            "differ in more than spaces, hyphens and capitals." % (files[same], name))
        files[same] = name
        found.append((name, branches))
    return found


def _slug(name):
    return re.sub(r"\s+", "-", name)


def _every_branch_in_one(features, came, since):
    """Raise Attention unless the branches of the features are exactly those that came in."""
    merged = dict.fromkeys(commit["branch"] for commit in came if commit["branch"])
    named = dict.fromkeys(branch for _, branches in features for branch in branches)
    missing = [branch for branch in merged if branch not in named]
    unknown = [branch for branch in named if branch not in merged]
    wrong = []
    if missing:
        wrong.append("these came in and belong to no feature: %s" % ", ".join(missing))
    if unknown:
        wrong.append("these did not come in since %s: %s" % (since[:12], ", ".join(unknown)))
    if wrong:
        raise Attention("the features have to take in every branch that came in since the last version, and only "
                        "those; %s. Nothing was started." % "; ".join(wrong))


# --- saving the tasks


def _write(repo, look, questions, in_orca):
    """Save the task of every question under a new number.

    Returns:
        (parts, new): the "parts" of the "look" entry, those carried over in their places, and the
        places of those that are to be asked now.
    """
    version, what = look["version"], look["what"]
    folder = repo.root / versions.LOOKS / version
    parts, new = [], []
    for question in questions:
        if not isinstance(question, Question):
            parts.append(question)  # answered already
            continue
        name = what if question.feature is None else "%s-%s" % (what, _slug(question.feature))
        try:
            folder.mkdir(parents=True, exist_ok=True)
            number = max(versions.look_numbers(repo, version, name), default=0)
            while True:
                number += 1
                answer = folder / ("%s-%d.md" % (name, number))
                task = folder / ("%s-%d.task.md" % (name, number))
                # A disk that ignores case shows the files of the feature "auth" under "Auth", too.
                if answer.exists() or answer.with_name(answer.name + ".part").exists():
                    continue
                text = question.task(ANSWER_TO % (answer, answer) if in_orca else "")
                try:
                    with open(task, "x", encoding="utf-8", errors="backslashreplace", newline="") as file:
                        file.write(text)
                    break
                except FileExistsError:
                    pass  # the same, or another veto look took the number just now
        except OSError as error:
            raise Attention("the task cannot be written into %s: %s" % (folder, error)) from None
        new.append(len(parts))
        parts.append({"feature": question.feature, "branches": question.branches,
                      "agent": question.adviser.agent, "model": question.adviser.model,
                      "effort": question.adviser.effort, "task_file": task.relative_to(repo.root).as_posix(),
                      "answer_file": answer.relative_to(repo.root).as_posix(), "dispatch": None, "workspace": None})
    for place, part in enumerate(parts):
        if place not in new:
            print("Answered already, so not asked again: %s" % part["answer_file"])
    return parts, new


def _about(look, part):
    feature = ", feature %s" % part["feature"] if part["feature"] else ""
    return "the %s of %s%s" % (look["what"], look["version"], feature)


def _who(part):
    return "%s (%s, %s)" % (part["model"], part["agent"], part["effort"])


# --- in Orca's sidebar


def _orca(repo, *args, timeout=60):
    orca = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    return subprocess.run([orca, *args], cwd=repo.root, capture_output=True, text=True, errors="replace",
                          stdin=subprocess.DEVNULL, timeout=timeout)


def _orca_repo(repo):
    """The id under which Orca knows this repository, or None: then the advisers run here."""
    if not (os.environ.get("ORCA_AGENT_SESSION_ID") or os.environ.get("ORCA_TERMINAL_HANDLE")):
        return None
    paths = {str(repo.root), os.path.realpath(repo.root)}
    why = "does not list this repository"
    try:
        done = _orca(repo, "repo", "list", "--json")
        try:
            for entry in json.loads(done.stdout)["result"]["repos"]:
                if os.path.realpath(entry["path"]) in paths:
                    return entry["id"]
        except (ValueError, KeyError, TypeError):
            done = _orca(repo, "repo", "list")  # lines of "<id>  <name>  <path>"
            for line in done.stdout.split("\n"):
                line = line.removesuffix("  (hidden)")
                if any(line.endswith("  " + path) for path in paths):
                    return line.split()[0]
            if done.returncode:
                why = "could not list its repositories: " + (done.stderr or done.stdout).strip()
    except (OSError, subprocess.TimeoutExpired) as error:
        why = "cannot be asked: %s" % error
    sys.stderr.write("veto: this session was opened by Orca, but Orca %s. The advisers run here and not in its "
                     "sidebar.\n" % why)
    return None


def _start_in_orca(repo, state, orca_repo, look, questions, name):
    """A workspace of its own in Orca's sidebar for each question. No CLI is ever run here instead."""
    parts, new = _write(repo, look, questions, in_orca=True)
    state.append("look", **look, parts=parts)  # before anybody is asked
    started, problem = 0, None
    try:
        with stoppable() as told:
            for place in new:
                stop_if(told)
                part = parts[place]
                got = _worker_start(repo, orca_repo, look, part, place + 1, name)
                part["dispatch"] = got.dispatch
                part["workspace"] = got.workspaces[0] if got.workspaces else None
                if got.problem:
                    problem = (part, got)
                    for workspace in got.workspaces:  # said at once, before a noted Ctrl-C ends this
                        print("Orca left a workspace behind. Remove it: %s" % _remove_command(workspace), flush=True)
                    break
                started += 1
                print("Asked %s about %s; the answer goes to %s." % (_who(part), _about(look, part),
                                                                    part["answer_file"]))
                if part["workspace"]:
                    print("  Once its points are passed on: %s" % _remove_command(part["workspace"]), flush=True)
    finally:
        state.append("look", **look, parts=parts)  # whatever Orca made, so that it can be found and removed
    if problem:
        part, got = problem
        keeps = "Those that did start go on. " if started else ""
        raise Attention("Orca did not start the adviser for %s: %s\nNothing runs here instead. %sveto look %s %s "
                        "--next asks the next adviser about what is not answered."
                        % (_about(look, part), got.problem, keeps, look["what"], look["version"]))
    print("Orca wakes you when an adviser is done. Its whole answer is in the file: do not copy it out of its "
          "chat.")


def _worker_start(repo, orca_repo, look, part, place, name):
    display = (name or "").strip() or "Look: %s %s" % (look["version"], look["what"])
    if part["feature"]:
        display += " · " + part["feature"]
    # A short ASCII name, for the workspace and its branch.
    version = re.sub(r"[^A-Za-z0-9.-]+", "-", look["version"])[:30]
    number = part["answer_file"].removesuffix(".md").rsplit("-", 1)[1]
    short = "look-%s-%s%s-%s" % (version, look["what"], place if part["feature"] else "", number)
    try:
        done = _orca(repo, "orchestration", "worker-start", "--environment", "local", "--worktree", "new-child",
                     "--repo", "id:" + orca_repo, "--base-branch", look["main"], "--name", short,
                     "--display-name", "%s · %s" % (display, part["model"]), "--setup", "skip",
                     "--agent", part["agent"], "--model", part["model"], "--effort", part["effort"],
                     "--task-title", display, "--spec-file", str(repo.root / part["task_file"]), "--json",
                     timeout=ORCA_WAITS)
    except subprocess.TimeoutExpired:
        return Started(None, [], "it did not answer within %g minutes. Look in the sidebar for a workspace it may "
                                 "have made." % (ORCA_WAITS / 60))
    except OSError as error:
        return Started(None, [], "it cannot be run: %s" % error)
    return _receipt(done)


def _receipt(done):
    """A Started, from what `orca orchestration worker-start --json` printed."""
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        reply = None
    reply = _table(reply)
    result, error = _table(reply.get("result")), _table(reply.get("error"))
    data = _table(error.get("data"))
    ids = [result.get("workspace"), data.get("workspace")]
    for items in (result.get("residualResources"), data.get("residualResources")):
        for item in items if isinstance(items, list) else []:
            if isinstance(item, str):
                kind, _, ident = item.partition(" ")  # "worktree <id>"
            else:
                kind, ident = _table(item).get("kind"), _table(item).get("path") or _table(item).get("id")
            if kind == "worktree":
                ids.append(ident)
    workspaces = list(dict.fromkeys(_folder(ident) for ident in ids if isinstance(ident, str) and ident))
    dispatch = result.get("dispatchId") or data.get("dispatchId")
    if done.returncode == 0 and reply.get("ok") is True and dispatch:
        return Started(dispatch, workspaces[:1], None)
    said = (error.get("message") or result.get("lastError") or done.stderr.strip() or done.stdout.strip()
            or "it ended with %d" % done.returncode)
    if result.get("failedStage"):
        said = "%s: %s" % (result["failedStage"], said)
    return Started(dispatch, workspaces, str(said))


def _table(value):
    return value if isinstance(value, dict) else {}


def _folder(workspace):
    """The path in Orca's id of a workspace, "<repository id>::<path>"."""
    repository, separator, path = workspace.partition("::")
    return path if separator and not repository.startswith("/") else workspace


def _remove_command(workspace):
    return "orca worktree rm --worktree %s --delete-branch" % shlex.quote("path:" + workspace)


# --- here, in a throwaway clone


def _run_here(repo, state, look, questions):
    """Ask them all at once in a throwaway clone of the repository at the commit that is looked at."""
    with stoppable() as told, _temporary_clone(repo, look["main"]) as folder:
        stop_if(told)
        parts, new = _write(repo, look, questions, in_orca=False)
        state.append("look", **look, parts=parts)  # before anybody is asked
        failed = _ask_here(repo, folder, look, [parts[place] for place in new], told)
    if failed:
        raise Attention("no answer for %d of %d:\n%s\nveto look %s %s --next asks the next adviser about what is "
                        "not answered." % (len(failed), len(new),
                                           "\n".join("  %s, %s: %s" % (_about(look, part), _who(part), why)
                                                     for part, why in failed), look["what"], look["version"]))
    print("Read the answers and tell the owner every point.")


@contextlib.contextmanager
def _temporary_clone(repo, commit):
    """A folder in the system's temporary folder that holds "project", a clone of the repository at
    `commit` which shares its objects. Nothing in the repository changes; all of it is removed."""
    try:
        folder = Path(tempfile.mkdtemp(prefix="veto-look-")).resolve()
    except OSError as error:
        raise Attention("no temporary folder can be made for the copy to look at: %s" % error) from None
    try:
        clone = folder / "project"
        repo.git(*IN_TEMPORARY, "clone", "--quiet", "--shared", "--no-checkout", "--template=",
                 "-c", "core.hooksPath=/dev/null", "--", str(repo.common), str(clone), cwd=folder)
        repo.git(*IN_TEMPORARY, "checkout", "--quiet", "--detach", commit, cwd=clone)
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _ask_here(repo, folder, look, parts, told):
    """Start a CLI for every part, wait for them all and keep what they answer.

    Returns:
        [(part, why)] of the parts that got no answer. Every process they started is stopped.
    """
    clone = folder / "project"
    env = _adviser_environment(repo)
    running, failed = {}, []  # running: number -> (part, process)
    try:
        for number, part in enumerate(parts):
            stop_if(told)
            print("Asking %s about %s ..." % (_who(part), _about(look, part)), flush=True)
            out, err = folder / ("%d.out" % number), folder / ("%d.err" % number)
            command = _command(part, repo.root / part["answer_file"], clone)
            try:
                with open(repo.root / part["task_file"], "rb") as task, open(out, "wb") as o, open(err, "wb") as e:
                    process = subprocess.Popen(command, cwd=clone, env=env, stdin=task, stdout=o, stderr=e,
                                               start_new_session=True)
            except OSError as error:
                failed.append((part, "%s cannot be run: %s" % (part["agent"], error)))
                continue
            running[number] = part, process
        if running:
            print("Waiting for the answers, which can take up to %g minutes." % (TIMEOUT / 60), flush=True)
        deadline = time.monotonic() + TIMEOUT
        waiting = dict(running)
        while waiting:
            stop_if(told)
            for number, (part, process) in list(waiting.items()):
                if process.poll() is None:
                    continue
                del waiting[number]
                why = _keep_answer(repo, part, process.returncode, folder / ("%d.out" % number),
                                   folder / ("%d.err" % number))
                if why:
                    failed.append((part, why))
                else:
                    print("Answered: %s" % part["answer_file"], flush=True)
            if waiting and time.monotonic() >= deadline:
                failed += [(part, "no answer within %g minutes, so it was stopped" % (TIMEOUT / 60))
                           for part, _ in waiting.values()]
                break
            time.sleep(POLL)
    finally:
        for _, process in running.values():
            kill_group(process)
    return failed


def _command(part, answer, clone):
    if part["agent"] == "codex":
        return ["codex", "exec", "-s", "read-only", "--ephemeral", "--skip-git-repo-check", "-m", part["model"],
                "-c", "model_reasoning_effort=" + part["effort"], "-o", "%s.part" % answer, "-C", str(clone), "-"]
    return ["claude", "-p", "--restricted", "--strict-mcp-config", "--tools", "Read,Grep,Glob,Bash",
            "--allowedTools", "Read", "Grep", "Glob", "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)",
            "--no-session-persistence", "--model", part["model"], "--effort", part["effort"],
            "--output-format", "json"]


def _adviser_environment(repo):
    """This environment without GIT_DIR and the like and without what belongs to this session."""
    of_git = set(repo.git("rev-parse", "--local-env-vars").split())
    return {name: value for name, value in os.environ.items()
            if name not in of_git and not _SESSION.fullmatch(name)}


def _keep_answer(repo, part, code, out, err):
    """Make the answer file of what the CLI left. Returns None, or why there is no answer."""
    answer = repo.root / part["answer_file"]
    draft = answer.with_name(answer.name + ".part")
    try:
        if part["agent"] == "claude":
            why = _claude_answer(code, out, err, draft)
        elif code:
            why = "codex ended with %d: %s" % (code, _last_words(err, out))
        elif not _has_text(draft):
            why = "codex wrote no answer"
        else:
            why = None
        if why is None:
            os.replace(draft, answer)
    except OSError as error:
        why = "its answer cannot be kept: %s" % error
    return why


def _claude_answer(code, out, err, draft):
    """Write the "result" of claude's JSON to `draft`. Returns None, or why there is no answer."""
    try:
        reply = _table(json.loads(out.read_bytes()))
    except ValueError:
        reply = {}
    result = reply.get("result")
    if reply.get("is_error"):
        return "claude failed: %s" % (str(result or reply.get("subtype") or "").strip()[:500] or "no reason given")
    if code:
        return "claude ended with %d: %s" % (code, _last_words(err, out))
    if not isinstance(result, str) or not result.strip():
        return "claude gave no answer: %s" % _last_words(err, out)
    draft.write_bytes(result.encode("utf-8", "backslashreplace"))
    return None


def _has_text(path):
    try:
        return bool(path.read_bytes().removeprefix(codecs.BOM_UTF8).strip())
    except FileNotFoundError:
        return False


def _last_words(*logs):
    """The end of what a CLI printed, from the first of `logs` that says anything."""
    for log in logs:
        try:
            text = log.read_bytes()[-2000:].decode(errors="replace").strip()
        except OSError:
            continue
        if text:
            return "\n".join(text.splitlines()[-5:])
    return "it said nothing"
