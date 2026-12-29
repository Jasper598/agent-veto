"""The files under <common Git dir>/agent-veto/ (handbook 4.7)."""

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from vetolib import osutil
from vetolib.repo import IN_TEMPORARY, Attention

SWEPT_COMMANDS = ("merge", "allow")
TEMPORARY = ".veto-tmp-"  # how the name of a file begins that is still being written
_TEMPORARY_NAME = re.compile(re.escape(TEMPORARY) + "[0-9a-f]{16}")  # the whole of it


_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_SHAPE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z")  # a time written with _FORMAT
_latest = ""  # the time that timestamp() gave last in this process


def timestamp(after=""):
    """Now in UTC, like "2026-12-23T10:00:00.123456Z". Later times compare greater as strings.

    veto compares such times to tell what came after what, and a computer's clock can be set back
    (under WSL it jumps back and forth by seconds). So this is always later than the last one it gave
    and than `after`, a time as it writes them: a microsecond later if the clock is not past them.
    """
    global _latest
    now = datetime.now(timezone.utc).strftime(_FORMAT)
    last = max(_latest, after)
    if now <= last:
        now = (datetime.fromisoformat(last) + timedelta(microseconds=1)).strftime(_FORMAT)
    _latest = now
    return now


def replace_file(path, data, mode=None):
    """Write `data` to `path` as a whole: after a power cut it holds the old content or the new one.

    Args:
        mode: the permissions of the file; those of any new file when None.

    A cut while it is being written leaves a temporary file beside `path`, under a name of its own
    that no other writer uses, for remove_temporary_files() to clear away later.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / (TEMPORARY + secrets.token_hex(8))
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    with os.fdopen(handle, "wb") as file:
        if mode is not None and not osutil.WINDOWS:  # Windows has no such permissions
            os.fchmod(file.fileno(), mode)
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    osutil.replace(temporary, path)
    if osutil.WINDOWS:  # a folder cannot be opened to be synced there
        return
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def remove_temporary_files(folders):
    """Remove what a cut left in `folders`. Call only while holding State.lock().

    Only names that replace_file() makes are removed; a file of the owner's that merely begins the
    same way stays.
    """
    for folder in folders:
        for path in folder.glob(TEMPORARY + "*"):
            if _TEMPORARY_NAME.fullmatch(path.name):
                osutil.unlink(path, missing_ok=True)


def _write_json(path, data):
    replace_file(path, json.dumps(data).encode() + b"\n", 0o600)


def _read_json(path):
    """The content of `path`, or None if there is no such file."""
    try:
        return json.loads(osutil.read_bytes(path))
    except FileNotFoundError:
        return None


class State:
    """What veto remembers about one repository. Folders are made when first written to."""

    def __init__(self, repo):
        self.repo = repo
        self.dir = repo.common / "agent-veto"
        self._log = self.dir / "log.jsonl"
        self._queue = self.dir / "queue"
        self._checkouts = self.dir / "checkouts"
        self._held = None  # the lock file, open, while lock() holds it

    # --- times

    @contextlib.contextmanager
    def _log_lock(self):
        """log.jsonl, open. Whoever writes a time, to the record or the queue, holds this lock on it."""
        self.dir.mkdir(parents=True, exist_ok=True)
        # A file of its own is locked, never the record: Windows would keep others from reading it.
        with _locked(self.dir / "log.lock"), open(self._log, "a+b") as file:
            yield file

    def _next_time(self):
        """timestamp() for what is written now: later than every time in the record and in the queue,
        also those of other processes. Call while holding _log_lock()."""
        written = self.entries()
        for path in self._queue.glob("[!.]*"):
            # A draft that cannot be read is for whoever reads the queue to tell about, not for this.
            with contextlib.suppress(OSError, ValueError):
                written.append(_read_json(path))
        times = (str(entry.get("at")) for entry in written if isinstance(entry, dict))
        return timestamp(max(filter(_SHAPE.fullmatch, times), default=""))

    # --- the record

    def append(self, kind, **fields):
        """Add one line to log.jsonl; safe when several processes do it. Returns the entry.

        Every entry has "kind" and "at"; `fields` must be JSON values. See handbook 4.7.
        """
        with self._log_lock() as file:
            entry = {"kind": kind, "at": self._next_time(), **fields}
            line = json.dumps(entry).encode() + b"\n"
            if file.seek(0, os.SEEK_END):
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":  # half a line, left by a power cut
                    line = b"\n" + line
            file.write(line)
            file.flush()
            os.fsync(file.fileno())
        return entry

    def entries(self):
        """All complete entries of log.jsonl, oldest first. Half-written lines are skipped."""
        found = []
        try:
            with open(self._log, "rb") as file:
                for line in file:
                    with contextlib.suppress(ValueError):
                        found.append(json.loads(line))
        except FileNotFoundError:
            pass
        return found

    # --- approvals, which the hook looks for by name

    def _approval_path(self, old, new):
        return self.dir / "approvals" / ("%s-%s.json" % (old, new))

    def approve(self, old, new, **info):
        """Let the base branch move from commit `old` to commit `new` (both full ids).

        `info` is kept in the file (branches, tested, owner, answer, outside). Returns its content.
        """
        content = {"base": old, "commit": new, **info, "at": timestamp()}
        _write_json(self._approval_path(old, new), content)
        return content

    def approval(self, old, new):
        """The content of the approval from `old` to `new`, or None."""
        return _read_json(self._approval_path(old, new))

    # --- what init added

    def installed(self):
        """What save_installed() stored, or None."""
        return _read_json(self.dir / "installed.json")

    def save_installed(self, data):
        """Store what installing added (a JSON value), replacing what was there."""
        _write_json(self.dir / "installed.json", data)

    # --- the queue: one file for each draft of each branch

    @contextlib.contextmanager
    def _queue_lock(self):
        self._queue.mkdir(parents=True, exist_ok=True)
        with _locked(self._queue / ".lock"):
            yield

    def _queued(self):
        """(path, entry) for every draft in the queue."""
        if not self._queue.is_dir():
            return
        for path in self._queue.iterdir():
            if not path.name.startswith("."):
                entry = _read_json(path)  # None: dropped a moment ago
                if entry is not None:
                    yield path, entry

    def hand_in(self, branch, commit):
        """Queue the draft `commit` (full id) of `branch` (short name). Needs no lock().

        A draft that is already queued stays as it is, keeping its place.
        Returns the queue entry: {"branch", "commit", "at"}.
        """
        key = hashlib.sha256(os.fsencode(branch)).hexdigest()  # alike names cannot collide
        path = self._queue / ("%s-%s" % (key, commit))
        with self._queue_lock(), self._log_lock():
            entry = _read_json(path)
            if entry is None:
                entry = {"branch": branch, "commit": commit, "at": self._next_time()}
                try:
                    _write_json(path, entry)
                except OSError as error:
                    if not (osutil.WINDOWS and len(str(path)) >= 259):
                        raise
                    raise Attention(
                        "the branch could not be queued: %s is longer than Windows allows unless long paths are "
                        "turned on (%s). Move the repository to a shorter path, or turn long paths on in Windows and "
                        "run git config --global core.longpaths true." % (path, error)) from None
        return entry

    def waiting(self):
        """The newest queued draft of each branch, in the order they were handed in.

        Changes nothing. Each item is {"branch", "commit", "at"}.
        """
        newest = {}
        for _, entry in self._queued():
            best = newest.get(entry["branch"])
            if best is None or entry["at"] > best["at"]:
                newest[entry["branch"]] = entry
        return sorted(newest.values(), key=lambda entry: (entry["at"], entry["branch"]))

    def still_waiting(self):
        """Who still waits to go in, for everything that says so.

        Returns:
            (waiting, gone): the drafts from waiting() that are not yet judged, and those among them
            whose commit is not in the repository any more, which counts as withdrawn.
        """
        record = self.entries()
        main = next((e["main"] for e in reversed(record) if e.get("kind") in ("init", "in")), None)
        answered = {(e["branch"], e["commit"]): e["at"] for e in record if e.get("kind") == "back"}
        waiting, gone = [], []
        for entry in self.waiting():
            if answered.get((entry["branch"], entry["commit"]), "") > entry["at"]:
                continue  # sent back since it was handed in
            if self.repo.rev(entry["commit"]) is None:
                gone.append(entry)
            elif main is None or self.repo.git("merge-base", "--is-ancestor", entry["commit"], main,
                                               ok=False).returncode:
                waiting.append(entry)
        return waiting, gone

    def drop(self, entry):
        """Take `entry` (from waiting()) and older drafts of its branch out of the queue.

        Drafts handed in after it stay. The oldest goes first and `entry` itself last, so that
        after a cut no older draft takes its place.
        """
        with self._queue_lock():
            gone = [(other["commit"] == entry["commit"], other["at"], path)
                    for path, other in self._queued()
                    if other["branch"] == entry["branch"]
                    and (other["commit"] == entry["commit"] or other["at"] <= entry["at"])]
            for _, _, path in sorted(gone):
                osutil.unlink(path)

    # --- temporary checkouts: written down before they exist, so that only ours are ever removed

    @contextlib.contextmanager
    def temporary_checkout(self, commit, command):
        """Context manager giving the path of a fresh detached checkout of `commit`.

        All files of the commit are in it, whatever the owner's sparse checkout leaves out; run
        further Git commands that change it with repo.IN_TEMPORARY. It lives in the system
        temporary folder and is removed on leaving the block. `command`
        is who made it ("merge", "allow", ...); sweep() only clears those of merge and allow,
        so a new command that needs lasting cleanup must be added to SWEPT_COMMANDS.
        """
        token = secrets.token_hex(8)
        path = Path(tempfile.gettempdir()).resolve() / ("veto-" + token)
        note = self._checkouts / ("%s-%s" % (command, token))
        try:  # from before the note is there: Ctrl-C may come right after it is written
            _write_json(note, {"path": str(path)})
            self.repo.git(*IN_TEMPORARY, "worktree", "add", "--quiet", "--detach", str(path), commit)
            # Git 2.36 and newer hand the owner's sparse patterns on to a new worktree. This removes
            # the copy of the new one, so that Git commands run by the tests keep all files too.
            osutil.unlink(self.repo.common / "worktrees" / path.name / "info" / "sparse-checkout", missing_ok=True)
            yield path
        finally:
            self._remove_checkout(note)

    def _notes(self):
        if not self._checkouts.is_dir():
            return []
        return sorted(p for p in self._checkouts.iterdir() if not p.name.startswith("."))

    def checkout_paths(self):
        """The paths of the temporary checkouts that are on record."""
        contents = (_read_json(note) for note in self._notes())
        return [Path(content["path"]) for content in contents if content is not None]

    def _remove_checkout(self, note):
        content = _read_json(note)
        if content is None:
            return
        path = Path(content["path"])
        self.repo.git(*IN_TEMPORARY, "worktree", "remove", "--force", "--force", str(path), ok=False)
        osutil.rmtree(path, ignore_errors=True)
        # Never `git worktree prune`: it also forgets the owner's worktrees on a detached disk.
        osutil.rmtree(self.repo.common / "worktrees" / path.name, ignore_errors=True)
        if not path.exists():
            osutil.unlink(note)

    def sweep(self):
        """Remove the checkouts that merge or allow left behind. Call only while holding lock()."""
        for note in self._notes():
            if note.name.rsplit("-", 1)[0] in SWEPT_COMMANDS:
                self._remove_checkout(note)

    @contextlib.contextmanager
    def lock(self, wait=True):
        """Context manager for the one lock under which the base branch moves. Not reentrant.

        Yields True once it is held, after sweep(). With wait=False it yields False at once when
        another process holds it, having touched nothing; with wait=True it says so on stderr
        and waits.
        """
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / "lock", "a") as file:
            if not osutil.lock(file, wait=False):
                if not wait:
                    yield False
                    return
                print("veto: waiting for another veto command to finish", file=sys.stderr, flush=True)
                osutil.lock(file)
            self._held = file
            try:
                self.sweep()
                yield True
            finally:
                self._let_go()

    def _let_go(self):
        """Release the lock that lock() holds, if remove() has not done so."""
        file, self._held = self._held, None
        if file is not None:
            osutil.unlock(file)
            file.close()

    def remove(self):
        """Delete veto's folder, the last step of uninstalling. Call only while holding lock().

        On Windows the lock file goes last, after it is let go: a veto init that was waiting for it may write its
        new records right then, and what it makes stays.

        Raises:
            Attention: on Windows, another program kept a file of it open.
        """
        if not osutil.WINDOWS:
            shutil.rmtree(self.dir)
            return
        try:  # Windows cannot delete a file that is open: all but the lock goes first, then the lock is let go
            for path in self.dir.iterdir():
                if path.name != "lock":
                    (osutil.rmtree if path.is_dir() else osutil.unlink)(path)
        except OSError as error:
            raise Attention("%s could not be deleted, because another program has a file of it open: %s. Close "
                            "it, then run veto uninstall --yes again." % (self.dir, error)) from None
        self._let_go()
        try:
            osutil.unlink(self.dir / "lock", missing_ok=True)
            osutil.rmdir(self.dir)  # only once it is empty
        except OSError as error:
            if self.dir.is_dir() and not any(path.name != "lock" for path in self.dir.iterdir()):
                print("veto: note: %s could not be removed, as something has it open: %s. It holds no records."
                      % (self.dir, error), file=sys.stderr)


@contextlib.contextmanager
def _locked(path):
    """Hold the lock on the file `path`, which holds nothing else."""
    with open(path, "a") as file:
        osutil.lock(file)
        try:
            yield
        finally:
            osutil.unlock(file)
