"""Running other programs: found on PATH, given their arguments as they are, and stopped with all that they
start (handbook 7, item 23).

On the POSIX systems a program runs in a session of its own and kill_group() signals the whole group. On
Windows it is put into a job object before it runs, which holds everything that it starts, also what stays
when the program itself has ended.
"""

import contextlib
import errno
import os
import re
import shutil
import signal
import subprocess

from vetolib import osutil

if osutil.WINDOWS:
    from vetolib import win32

_CREATE_SUSPENDED = 0x4
_RUNNABLE = (".com", ".exe", ".bat", ".cmd")  # what Windows starts by its name
_BATCH = (".bat", ".cmd")  # which cmd.exe runs, reading its command line again
_PLAIN = re.compile(r"[A-Za-z0-9#$*+\-./:?@\\_]+")  # cmd.exe takes these as they are
_LINE_LIMIT = 8191  # characters that a command line of cmd.exe may have
# Set where Windows would search the current folder before PATH: that folder is often a project veto knows
# nothing about, whose files must not be run in the place of the real programs.
HERE_LAST = "NoDefaultCurrentDirectoryInExePath"


def _variable(env, name):
    """The value of the variable `name` in `env` (this process's when None)."""
    if env is None:
        return os.environ.get(name)
    if name in env or not osutil.WINDOWS:
        return env.get(name)
    return next((value for key, value in env.items() if key.upper() == name), None)


def which(name, env=None):
    """The full path of the program that `name` stands for on the PATH of `env`, or None.

    On Windows, unlike shutil.which(), the current folder is not searched, nor any folder of PATH that is
    given relative to it.
    """
    path = _variable(env, "PATH")
    if not osutil.WINDOWS:
        return shutil.which(name, path=path)
    endings = [end for end in (_variable(env, "PATHEXT") or "").lower().split(";") if end in _RUNNABLE]
    endings = endings or list(_RUNNABLE)
    names = [name] if name.lower().endswith(tuple(endings)) else [name + end for end in endings]
    if os.path.dirname(name):
        folders = [""]  # where it is, is given
    else:
        folders = [folder.strip('"') for folder in (path or "").split(os.pathsep)]
        folders = [folder for folder in folders if os.path.isabs(folder)]  # not "", "." or the like
    for folder in folders:
        for candidate in names:
            found = os.path.join(folder, candidate)
            if os.path.isfile(found):
                return found
    return None


def _batch_quoted(text, always=False):
    """`text` as an argument on a command line that cmd.exe reads before the batch file and the program that the
    batch file runs do: nothing in it is taken for a command, and both get it as it is."""
    plain = not always and _PLAIN.fullmatch(text) and not text.endswith("\\")
    quoted, slashes = [], 0
    for char in text:
        if char == "\\":
            slashes += 1
        else:
            if char == '"':  # doubled, with the backslashes before it doubled as well
                quoted.append("\\" * slashes + '"')
            elif char == "%":  # "%cd:~,%" is nothing: what comes after it cannot name a variable
                quoted.append("%%cd:~,")
            slashes = 0
        quoted.append(char)
    if plain:
        return "".join(quoted)
    return '"%s%s"' % ("".join(quoted), "\\" * slashes)


def _batch_line(script, args):
    """The command line that runs the batch file `script` with `args`."""
    args = [os.fsdecode(arg) for arg in args]
    if any(char in arg for arg in args for char in "\r\n\0"):
        raise OSError("%s is a batch file, which cannot be given an argument with a line break" % script)
    cmd = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "cmd.exe")
    inner = " ".join([_batch_quoted(script, always=True), *map(_batch_quoted, args)])
    line = '"%s" /e:ON /v:OFF /d /s /c "%s"' % (cmd, inner)
    if len(line) > _LINE_LIMIT:
        raise OSError("%s is a batch file, and its command line would be too long" % script)
    return line


def command_line(args, env=None):
    """What to give subprocess to run the program args[0] of the PATH of `env` with the other arguments just as
    they are. On the POSIX systems that is `args`.

    Raises:
        OSError: on Windows, there is no such program, or it cannot be given these arguments.
    """
    if not osutil.WINDOWS:
        return args
    program = which(args[0], env)
    if program is None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), args[0])
    if program.lower().endswith(_BATCH):
        return _batch_line(program, args[1:])
    return [program, *args[1:]]


def shell_command(command):
    """`command` as it is given to the shell that runs it: sh on the POSIX systems, cmd.exe on Windows.

    Raises:
        ValueError: on Windows, it has more than one line, of which cmd.exe would run only the first and call
            that a success.
    """
    if not osutil.WINDOWS:
        return command
    command = command.strip()
    if "\n" in command or "\r" in command:
        raise ValueError("cmd.exe on Windows runs only the first line of a command of several lines: join them "
                         "with && or put them into a script")
    return command


def popen(command, **options):
    """subprocess.Popen() of `command`, whose processes kill_group() stops all together. On Windows `command` is
    what command_line() gave, or a string with shell=True."""
    if not osutil.WINDOWS:
        return subprocess.Popen(command, start_new_session=True, **options)
    if not options.get("shell"):
        env = options.get("env")
        options["env"] = {**osutil.without(os.environ if env is None else env, [HERE_LAST]), HERE_LAST: "1"}
    # Suspended until it is in its job, so that nothing it starts can get out.
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | _CREATE_SUSPENDED
    process = subprocess.Popen(command, creationflags=flags, **options)
    try:
        process.veto_job = win32.new_job(int(process._handle))
        win32.resume(int(process._handle))
    except BaseException:
        kill_group(process)
        raise
    return process


def _taskkill(pid):
    """Stop the process `pid` and those below it, as Windows knows them."""
    program = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "taskkill.exe")
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run([program, "/T", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=30)


def kill_group(process):
    """Stop `process`, which popen() started, and whatever it started that still runs, and wait for `process`."""
    if not osutil.WINDOWS:
        with contextlib.suppress(ProcessLookupError, PermissionError):  # macOS: PermissionError for the dead
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        return
    job = process.__dict__.pop("veto_job", None)
    if process.poll() is None:  # taskkill finds the others through the first one, so only while that runs
        _taskkill(process.pid)
    if job is not None:
        win32.end_job(job)
    with contextlib.suppress(OSError):
        process.kill()
    process.wait()


def release(process):
    """Let go of `process`, which has ended: what it started goes on running."""
    job = process.__dict__.pop("veto_job", None)
    if job is not None:
        win32.release_job(job)


def captured(args, *, cwd, timeout, env=None, text=False):
    """Run the program args[0] of PATH without input. Returns the CompletedProcess, with its output as bytes,
    or as str read as UTF-8 with `text`.

    Raises:
        OSError: it cannot be run.
        subprocess.TimeoutExpired: it took longer than `timeout` seconds. On Windows everything it started is
            stopped then, so that nothing keeps its output open.
    """
    options = {"cwd": cwd, "env": env, "stdin": subprocess.DEVNULL}
    if text:
        options.update(encoding="utf-8", errors="replace")
    if not osutil.WINDOWS:
        return subprocess.run(args, capture_output=True, timeout=timeout, **options)
    process = popen(command_line(args, env), stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
    try:
        out, err = process.communicate(timeout=timeout)
    except BaseException:
        kill_group(process)
        with contextlib.suppress(Exception):  # read what is left and close the pipes
            process.communicate(timeout=10)
        raise
    release(process)
    return subprocess.CompletedProcess(args, process.returncode, out, err)
