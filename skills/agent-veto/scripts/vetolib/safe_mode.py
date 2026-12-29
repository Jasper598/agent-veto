"""Safe mode: veto met something it did not foresee, so it shuts the door and says so (handbook 4.8).

The file safe-mode.json in the common Git directory is what counts: while it is there, the hook
refuses every move of the main branch. For the commands:

    unforeseen(error)             is this an error that leads into safe mode?
    enter(repo, command, error)   go into safe mode
    shut_on_fault(repo, command)  around the work done under State.lock(): shut the door before letting go
    current(repo)                 are we in it, since when and why?
    require_none(repo)            stop if we are
    message(repo, safe)           what to tell the owner, with safe from enter() or current()
    entry(repo, safe), leave(repo)  to record the end of it and end it, after everything has been checked
"""

import contextlib
import json
import platform
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

import vetolib
from vetolib import door, osutil, updates
from vetolib.repo import Attention, Repo, Unforeseen
from vetolib.state import State, replace_file, timestamp


class SafeMode(NamedTuple):
    """What safe-mode.json holds; a field is None where the file cannot be read.

    at: when it began. command: which command met the error. error: one sentence about it.
    log: the file with the details. version: of the veto that met it.
    shut: False only if enter() could not write the file, so that nothing shuts the door.
    again: a sentence about a further error that enter() was given while in safe mode already.
    """

    at: "str | None" = None
    command: "str | None" = None
    error: "str | None" = None
    log: "str | None" = None
    version: "str | None" = None
    shut: bool = True
    again: "str | None" = None


_STORED = ("at", "command", "error", "log", "version")


def _path(repo):
    return State(repo).dir / "safe-mode.json"


def unforeseen(error):
    """True if `error` is one that veto did not foresee.

    An Attention, Ctrl-C, output that was cut off (`| head`) and a plain exit are foreseen.
    """
    return not (isinstance(error, (Attention, KeyboardInterrupt, SystemExit)) or osutil.output_cut_off(error))


def current(repo):
    """The SafeMode that `repo` is in, or None. A file that cannot be read counts as being in it."""
    try:
        data = json.loads(osutil.read_bytes(_path(repo)))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        data = {}
    return SafeMode(*(data[name] if isinstance(data.get(name), str) else None for name in _STORED))


def require_none(repo):
    """Raise Attention with the message if `repo` is in safe mode. Writes nothing."""
    safe = current(repo)
    if safe is not None:
        raise Attention(message(repo, safe))


@contextlib.contextmanager
def shut_on_fault(repo, command):
    """For the work done under State.lock(): an error that was not foreseen shuts the door before the
    lock is released, so that whoever waits for it finds it shut. enter() does the rest."""
    try:
        yield
    except BaseException as error:
        if unforeseen(error):
            with contextlib.suppress(Exception):  # enter() tries again and says what went wrong
                _shut(repo, command, error)
        raise


def _shut(repo, command, error):
    """Write safe-mode.json: from here on the door is shut. Returns the SafeMode, which has no log yet.

    Asked again about the same error, it returns what it returned before.
    """
    done = getattr(error, "veto_shut", None)
    if done is not None:
        return done
    sentence = _sentence(command, error)
    first = current(repo)
    if first is not None:
        safe = first._replace(again=sentence)
    else:
        stored = {"at": timestamp(), "command": command, "error": sentence, "log": None,
                  "version": vetolib.VERSION}
        safe = SafeMode(**stored, shut=_store(repo, stored))
    with contextlib.suppress(AttributeError):
        error.veto_shut = safe
    return safe


def _store(repo, stored):
    """Write safe-mode.json. False if nothing shuts the door."""
    try:
        replace_file(_path(repo), json.dumps(stored).encode() + b"\n", 0o600)
    except OSError:
        try:
            _path(repo).touch()  # an empty file shuts the door too, and needs no room on a full disk
        except OSError:
            return False
    return True


def enter(repo, command, error):
    """Go into safe mode because `command` ("merge", "init", ...) met `error`. Returns the SafeMode.

    The door is shut first; then the details go to a log file and safe-mode.json is told where. In
    safe mode already, the first reason stays and the details are added to its log. A disk that is
    full or cannot be written does not make this raise.
    """
    safe = _shut(repo, command, error)
    details = _details(repo, command, error, timestamp() if safe.again else safe.at)
    if safe.again:
        return safe._replace(log=_write_log(repo, "\n--- again, in safe mode already ---\n" + details, safe.log))
    log = _write_log(repo, details)
    shut = safe.shut
    if log and _path(repo).exists():
        stored = {name: getattr(safe, name) for name in _STORED}
        shut = _store(repo, {**stored, "log": log}) or shut  # if it cannot be noted, the door is shut all the same
    return safe._replace(log=log, shut=shut)


def entry(repo, safe):
    """The fields of the "safe-mode" entry for log.jsonl, to which the owner's answer is added.

    since tells one time in safe mode from another, also when the file cannot be read.
    """
    since = safe.at
    if since is None:  # then when the file was last written
        written = datetime.fromtimestamp(_path(repo).lstat().st_mtime, timezone.utc)
        since = written.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return {"since": since, "command": safe.command, "error": safe.error, "log": safe.log,
            "version": safe.version}


def leave(repo):
    """End safe mode: delete the file. Call only when everything is in order and written down, while
    holding State.lock()."""
    osutil.unlink(_path(repo), missing_ok=True)


def _sentence(command, error):
    try:
        said = str(error).strip().split("\n")[0][:200].rstrip(".")
    except Exception:
        said = ""
    if isinstance(error, Unforeseen):
        return "veto %s did not get the result it should have: %s." % (command, said)
    what = type(error).__name__ + (": " + said if said else "")
    return "veto %s stopped on an error that it did not foresee (%s)." % (command, what)


def _details(repo, command, error, at):
    """The text for the log: everything that helps to find the fault."""
    lines = []
    for name, value in (("time", lambda: at), ("command", lambda: command),
                        ("command line", lambda: " ".join(map(osutil.quote, sys.argv))), ("veto", lambda: vetolib.VERSION),
                        ("git", lambda: repo.git("version")), ("python", lambda: sys.version),
                        ("system", platform.platform),
                        ("error", lambda: "\n" + "".join(traceback.format_exception(error)))):
        try:
            lines.append("%s: %s" % (name, value()))
        except Exception as failed:  # perhaps what is broken: Git, for one
            lines.append("%s: unknown (%s)" % (name, type(failed).__name__))
    return "\n".join(lines) + "\n"


def _write_log(repo, text, log=None):
    """Add `text` to the file `log`, or to a new log file. Returns its path, or None if nothing works.

    A new one goes into .shared_agent/logs, and into veto's own folder while the owner's project
    has no .shared_agent: nothing new is made there.
    """
    shared = repo.root / ".shared_agent"
    folders = ([shared / "logs"] if shared.is_dir() else []) + [State(repo).dir]
    name = "%s-safe-mode.log" % timestamp().replace(":", "")
    for path in ([Path(log)] if log else []) + [folder / name for folder in folders]:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "ab") as file:
                file.write(text.encode(errors="backslashreplace"))
            return str(path)
        except OSError:
            pass
    return None


# --- what the owner is told


def message(repo, safe):
    """What to tell the owner: what happened, where the project stands, updates, and the way out.

    Whole sentences and no traceback. Looks for updates, which may take updates.TIMEOUT seconds.
    """
    with contextlib.suppress(Exception):
        repo = Repo(repo.root)  # init may have set the main branch since `repo` was made
    if safe.at and safe.error:
        happened = "veto is in safe mode since %s %s UTC. %s" % (safe.at[:10], safe.at[11:16], safe.error)
    else:
        happened = ("veto is in safe mode. When and why it began is not known, because %s cannot be read."
                    % _path(repo))
    if safe.again:
        happened += " Just now it happened again: " + safe.again
    if safe.log:
        happened += " The details are in %s and stay on this computer." % safe.log
    else:
        happened += " There is no log of the details."
    return "\n\n".join((
        happened,
        "%s %s" % (door_now(repo, safe), _standing(repo)),
        updates.advice(),
        "Tell the owner now, in plain words: what happened, where the project stands and whether there "
        "is an update.",
        "Only the owner can end safe mode. When they say so, after any update: veto init --yes --said "
        "%s (or --item <n>). veto then checks the door, the record, the queue, "
        "the settings and the main branch again, and ends safe mode only if all of them are right. If "
        "even that does not run, the owner can switch veto's door off altogether: git config --unset "
        "agent-veto.base" % osutil.in_quotes("<the owner's exact words>")))


def door_now(repo, safe):
    """One or two sentences about the door, saying no more than was looked at."""
    said = _lock_now(repo, safe)
    if safe.command == "uninstall" or (safe.again or "").startswith("veto uninstall "):
        said += (" Uninstalling stopped halfway, so the door may be gone already. veto uninstall --yes finishes "
                 "it; veto init --yes with the owner's words puts the door back.")
    return said


def _lock_now(repo, safe):
    if not safe.shut:
        return ("The door is NOT shut, because %s could not be written. Let nothing into the main branch "
                "until the owner has decided what to do." % _path(repo))
    try:
        locked = repo.base is not None and all(door._in_order(place) for place in door.hook_places(repo))
    except Exception:
        locked = False
    if not locked:
        return ("veto's lock is not fully in place in this repository, so safe mode cannot be counted on "
                "to stop Git from moving the main branch.")
    return "The door is shut: nothing goes into %s until safe mode ends." % repo.base


def _standing(repo):
    """Where the main branch is, and whether that is what veto's record says."""
    base = repo.base
    if base is None:
        return "No main branch is set for veto here, so it cannot say where the project should stand."
    try:
        state = State(repo)
        now = repo.branch_tip(base)
        was = next((e["main"] for e in reversed(state.entries()) if e.get("kind") in ("init", "in")), None)
        record = ("veto has no record of where it should be." if was is None else
                  "veto's record says it should be at %s." % was[:12])
        if now is None:
            return "The main branch %s is gone, and %s" % (base, record)
        if repo.git("symbolic-ref", "-q", "refs/heads/" + base, ok=False).returncode == 0:
            return "%s is no longer an ordinary branch but a symbolic ref, and %s" % (base, record)
        if now == was:
            return "%s is at %s, which is where veto's record says it should be." % (base, now[:12])
        if (was and repo.rev(was) and repo.is_ancestor(was, now)
                and (state.approval(was, now) is not None or door._remote_has(repo, now))):
            return ("%s is at %s and the record still says %s. The door allowed that move; it is only not "
                    "written down yet." % (base, now[:12], was[:12]))
        if was is None:
            return "%s is at %s, and %s" % (base, now[:12], record)
        return ("%s is at %s, but %s The two do not match. veto status shows how to put that right."
                % (base, now[:12], record))
    except Exception:  # whatever brought us here may be in the way
        return "veto could not read where %s stands." % base
