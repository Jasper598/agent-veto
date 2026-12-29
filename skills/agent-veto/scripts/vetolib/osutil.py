"""Files, locks, paths and text where Windows differs from Linux and macOS (handbook 7, item 23).

On Windows a file that somebody has open can be neither replaced nor removed, and for a moment a page of
veto panel or a virus scanner may have one open: those steps are tried again. Locks are taken on files of
their own that hold nothing, because Windows keeps others from reading the locked bytes.
"""

import contextlib
import errno
import os
import shlex
import shutil
import stat
import sys
import time
from pathlib import Path

WINDOWS = os.name == "nt"
if WINDOWS:
    from vetolib import win32
else:
    import fcntl

TRIES, PAUSE = 8, 0.025  # how often and after how many seconds a step is tried again on Windows
LOCK_POLL = 0.05  # seconds between two tries for a lock that another holds, on Windows


# --- files


def _retried(action, *args):
    """action(*args). On Windows a PermissionError is tried again a few times before it is raised."""
    for _ in range(TRIES - 1):
        try:
            return action(*args)
        except PermissionError:
            if not WINDOWS:
                raise
            time.sleep(PAUSE)
    return action(*args)


def replace(source, target):
    """os.replace(), which puts `source` in the place of `target` at once."""
    _retried(os.replace, source, target)


def rename(source, target):
    """os.rename(). On Windows it does not take the place of a file that is there."""
    _retried(os.rename, source, target)


def unlink(path, missing_ok=False):
    """Remove the file `path`."""
    _retried(Path(path).unlink, missing_ok)


def rmdir(path):
    """Remove the empty folder `path`."""
    _retried(os.rmdir, path)


def read_bytes(path):
    """path.read_bytes(), also while another veto is replacing or removing that file."""
    return _retried(path.read_bytes)


def _writable_again(function, path, error):
    """Take away the read-only mark that stops shutil.rmtree() on Windows, as Git's objects have it, and try
    again."""
    if function not in (os.unlink, os.rmdir):
        raise error[1] if isinstance(error, tuple) else error
    if not os.path.islink(path):
        with contextlib.suppress(OSError):
            os.chmod(path, stat.S_IWRITE)
    function(path)


def _as_far_as_possible(function, path, error):
    """_writable_again() for the last pass, on which one file that stays is no reason to keep the rest."""
    with contextlib.suppress(OSError):
        _writable_again(function, path, error)


def rmtree(path, ignore_errors=False):
    """shutil.rmtree(), which on Windows also removes read-only files and waits a moment for files that somebody
    still has open. With `ignore_errors`, what cannot be removed stays and nothing is said."""
    if not WINDOWS:
        shutil.rmtree(path, ignore_errors=ignore_errors)
        return
    handler = "onexc" if sys.version_info >= (3, 12) else "onerror"
    for attempt in range(1, TRIES + 1):
        try:
            shutil.rmtree(path, **{handler: _writable_again})
            return
        except OSError:
            if not os.path.lexists(path):
                return
            if attempt == TRIES:
                if not ignore_errors:
                    raise
                shutil.rmtree(path, **{handler: _as_far_as_possible})  # what can go, goes
                return
        time.sleep(PAUSE * attempt)


# --- locks


def lock(file, shared=False, wait=True):
    """Lock the open `file`, shared or for this process alone. Returns False, having waited for nothing, when
    `wait` is False and another has it. Closing the file releases it; unlock() does so first."""
    if not WINDOWS:
        kind = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        if not wait:
            try:
                fcntl.flock(file, kind | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True
        fcntl.flock(file, kind)
        return True
    while not win32.try_lock(file, shared):
        if not wait:
            return False
        time.sleep(LOCK_POLL)  # msvcrt.locking() gives up after ten seconds; Ctrl-C ends this at once
    return True


def unlock(file):
    """Release the lock that lock() took on the open `file`."""
    if WINDOWS:
        win32.unlock(file)
    else:
        fcntl.flock(file, fcntl.LOCK_UN)


# --- paths


def path_key(path):
    """One spelling for all the ways to write the same path: links followed, and on Windows one case and one
    kind of slash. For comparing paths, never for writing to them."""
    return os.path.normcase(os.path.realpath(path))


def same_path(first, second):
    """True if both name the same file or folder."""
    return path_key(first) == path_key(second)


def is_within(path, folder):
    """True if `path` is `folder` or lies inside it, however either is written."""
    path, folder = path_key(path), path_key(folder)
    return path == folder or path.startswith(os.path.join(folder, ""))


# --- text, commands and the environment


def decode(data):
    """What Git printed, as str. Bytes that are not UTF-8, as in an old file name, survive encode()."""
    return data.decode("utf-8", "surrogateescape") if WINDOWS else os.fsdecode(data)


def encode(text):
    """decode() undone."""
    return text.encode("utf-8", "surrogateescape") if WINDOWS else os.fsencode(text)


def quote(text):
    """`text` as one argument of a command that is printed for someone to run. On Windows in double quotes,
    which cmd.exe, PowerShell and Git Bash all take."""
    if not WINDOWS:
        return shlex.quote(text)
    if text and all(c.isalnum() or c in "_-./:+=@," for c in text):
        return text
    return '"%s"' % text.replace('"', '\\"')


def in_quotes(words):
    """`words`, such as "<their exact words>", in the quotes that a printed command line needs."""
    return ('"%s"' if WINDOWS else "'%s'") % words


def without(env, names):
    """A copy of `env` without the variables `names`, whatever their case: Windows writes all names of
    variables in capitals."""
    gone = {name.upper() for name in names}
    return {name: value for name, value in env.items() if name.upper() not in gone}


def output_cut_off(error):
    """True if `error` says that whoever read the output has gone, as with `| head`. Python on Windows says
    that with an OSError of "invalid argument"."""
    if isinstance(error, BrokenPipeError):
        return True
    return (WINDOWS and isinstance(error, OSError) and error.errno == errno.EINVAL and error.winerror is None
            and any(win32.reader_gone(stream) for stream in (sys.stdout, sys.stderr)))
