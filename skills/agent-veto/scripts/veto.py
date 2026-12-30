"""agent-veto: the one entry point. Exit codes: 0 done, 1 sent back, 2 somebody has to act.

Each command is a module in vetolib with run(repo, args) returning 0 or 1; init and uninstall
are both in vetolib/install.py, and panel has cmd_panel(repo, port=, open_browser=) instead. args has
.command, .repository and:
    init:             .yes (bool), and at most one of .item (str) and .said (str)
    uninstall:        .yes (bool)
    merge:            .branches (list of names, possibly empty)
    write:            .branch, .task_file, .file (list of the --file paths, possibly empty) and .writer (str)
    allow:            .branch (name or None), exactly one of .item (str) and .said (str), and .outside (bool)
    look:             .what ("plan" or "code"), .version, .feature (list of the --feature texts, possibly
                      empty), .adviser (str or None), .next (bool) and .name (str or None)
    start:            .version, exactly one of .item (str) and .said (str), and .no_look (bool)
    release:          .version, at most one of .item (str) and .said (str), and .no_look (bool)
    status:           nothing more
    panel:            .port (int, 0 for any free one) and .no_open (bool)

merge, write, allow, look, start, release, init --yes and uninstall --yes go into safe mode
(vetolib/safe_mode.py) on an error that veto did not foresee.

This file keeps to old syntax so that an old Python can still say what is wrong.
"""

import sys

if sys.version_info < (3, 11):
    sys.stderr.write("veto needs Python 3.11 or newer, and this is Python %d.%d.\n" % sys.version_info[:2])
    sys.exit(2)

sys.dont_write_bytecode = True  # leave no __pycache__ in the installed skill

# Everything is imported before a command starts: `veto merge` may be updating these very files.
try:
    import argparse
    import os
    import signal
    import traceback

    from vetolib import (allow, door, install, look, merge, osutil, panel, release, safe_mode, start, status, updates,
                         write)
    from vetolib.repo import Attention, Repo
    from vetolib.state import State
except Exception:  # never 1, which would blame a change for this
    import traceback
    traceback.print_exc()
    sys.stderr.write("veto: veto itself is broken: its own files cannot be loaded. Install the agent-veto "
                     "skill again. No change is to blame.\n")
    sys.exit(2)

COMMANDS = {"init": install, "uninstall": install, "merge": merge, "write": write, "allow": allow, "look": look,
            "start": start, "release": release, "status": status, "panel": panel}
# These change things whatever their options: they stop in safe mode, and a fault in them leads into it.
CHANGING = ("merge", "write", "allow", "look", "start", "release")
# These open also in safe mode or with a broken door, and show what is wrong, so that it can be fixed.
SHOWING = ("status", "panel")


def _port(text):
    if not (text.isascii() and text.isdigit() and int(text) <= 65535):
        raise argparse.ArgumentTypeError("a port is a number from 0 to 65535, not %r" % text)
    return int(text)


def parse(argv):
    # A shortened option is not the option: --y must not pass for --yes.
    exact = {"allow_abbrev": False}
    parser = argparse.ArgumentParser(prog="veto", description="Only tested changes get into the main branch.",
                                     **exact)
    parser.add_argument("-C", dest="repository", metavar="REPOSITORY", default=".",
                        help="the repository to work on (default: the current folder)")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    init = commands.add_parser("init", help="list what installing would change", **exact)
    uninstall = commands.add_parser("uninstall", help="list what would be removed", **exact)
    for command in (init, uninstall):
        command.add_argument("--yes", action="store_true", help="do it")
    word = init.add_mutually_exclusive_group()
    word.add_argument("--item", metavar="N", help="to end safe mode: the Orca item with the owner's answer")
    word.add_argument("--said", metavar="TEXT", help="to end safe mode: the owner's own words")
    merge = commands.add_parser("merge", help="test branches as one batch and let in the good ones", **exact)
    merge.add_argument("branches", nargs="*", metavar="branch")
    write = commands.add_parser("write", help="have a writer with a command or an API make a change on a branch",
                                **exact)
    write.add_argument("branch")
    write.add_argument("--task-file", required=True, metavar="PATH", help="the file that says what to do")
    write.add_argument("--file", action="append", default=[], metavar="PATH",
                       help="a file of the branch that the writer is given, once for each")
    write.add_argument("--writer", default="1", metavar="N",
                       help="which [[writers]] row, by number from 1 or by name (default: 1)")
    allow = commands.add_parser("allow", help="let in without tests, on the owner's word", **exact)
    allow.add_argument("branch", nargs="?", help="leave out for the owner's own work on the main branch")
    word = allow.add_mutually_exclusive_group(required=True)
    word.add_argument("--item", metavar="N", help="the Orca item that holds the owner's answer")
    word.add_argument("--said", metavar="TEXT", help="the owner's own words")
    allow.add_argument("--outside", action="store_true",
                       help="claim the commits that are on the main branch without having come through the door")
    look = commands.add_parser("look", help="another AI looks at the plan or the code of a version", **exact)
    look.add_argument("what", choices=("plan", "code"))
    look.add_argument("version")
    look.add_argument("--feature", action="append", default=[], metavar="TEXT",
                      help="for code, once for each feature: '<name>=<branch>,<branch>'")
    look.add_argument("--adviser", metavar="N",
                      help="ask this [[advisers]] row, by number from 1 or by name (default: 1)")
    look.add_argument("--next", action="store_true", help="ask the next adviser what the last one did not answer")
    look.add_argument("--name", metavar="TEXT", help="the name the owner sees in Orca's sidebar")
    start = commands.add_parser("start", help="start a version, on the owner's word", **exact)
    release = commands.add_parser("release", help="list what a version holds, and tag it on the owner's word",
                                  **exact)
    for command, required in ((start, True), (release, False)):
        command.add_argument("version")
        word = command.add_mutually_exclusive_group(required=required)
        word.add_argument("--item", metavar="N", help="the Orca item that holds the owner's answer")
        word.add_argument("--said", metavar="TEXT", help="the owner's own words")
        command.add_argument("--no-look", action="store_true", help="the owner says that no look is needed")
    commands.add_parser("status", help="the door, the queue and what to do next", **exact)
    page = commands.add_parser("panel", help="a page on this computer to see the project and choose the AIs", **exact)
    page.add_argument("--port", type=_port, default=0, metavar="N", help="the port on 127.0.0.1 (default: a free one)")
    page.add_argument("--no-open", action="store_true", help="do not open the browser")
    return parser.parse_args(argv)


def _check_door(repo, command):
    """door.check(), telling about every hook that had to be put back."""
    written = []
    try:
        door.check(repo, State(repo), written)
    except Attention:
        # status and panel go on: they say what is wrong with each place, along with everything else.
        if command not in SHOWING or repo.base is None:
            raise
    except OSError:
        if command != "panel":
            raise
    finally:
        for place in written:
            sys.stderr.write("veto: the hook at %s was missing or not as it should be and has been written "
                             "again: if veto was just updated, that is why; if it was not, something removed "
                             "or changed it, and the owner has to be told.\n" % place)


def _changes(args):
    """True for a command that changes things: only such a one leads into safe mode."""
    return args.command in CHANGING or args.command in ("init", "uninstall") and args.yes


def _run(args):
    repo = None
    try:
        command = COMMANDS[args.command]
        repo = Repo(args.repository)
        if args.command in CHANGING:
            safe_mode.require_none(repo)  # before anything is looked at, written or queued
        elif args.command in SHOWING:
            safe = safe_mode.current(repo)
            if safe:  # first, so that it is said whatever else goes wrong
                print(safe_mode.message(repo, safe), end="\n\n", flush=True)
        if command is not install:
            _check_door(repo, args.command)
        if command is panel:
            code = panel.cmd_panel(repo, port=args.port, open_browser=not args.no_open)
        else:
            code = command.run(repo, args)
        if code not in (0, 1):
            raise ValueError("%s.run returned %r, not 0 or 1" % (command.__name__, code))
        return code
    except Attention as attention:
        sys.stderr.write("veto: %s\n" % attention)
        return 2
    except BaseException as error:  # never 1: that would blame a change for a fault of veto's own
        if not osutil.output_cut_off(error):
            return _failed(args, repo, error)
        _to_nowhere_if_gone(sys.stdout)  # `| head`: whoever read the output has enough
        sys.stderr.write("veto: the output was cut off, so veto stopped here. Run the command again.\n")
        return 2


def _failed(args, repo, error):
    """Say what to do about an error that no command answers for. Returns the exit code."""
    if not safe_mode.unforeseen(error):  # Ctrl-C
        traceback.print_exception(error)
    elif repo is None or not _changes(args):
        traceback.print_exception(error)
        if repo is None:
            sys.stderr.write("veto: this went wrong before veto knew the repository, so it shut no door: the lock "
                             "is as it was before. Tell the owner.\n")
        sys.stderr.write("veto: %s\n" % updates.advice())
    else:
        try:
            safe = safe_mode.enter(repo, args.command, error)
            if safe.log is None:
                traceback.print_exception(error)
            sys.stderr.write("veto: %s\n" % safe_mode.message(repo, safe))
        except BaseException as second:
            traceback.print_exception(error)
            traceback.print_exception(second)
    return 2


def _to_nowhere_if_gone(stream):
    """If nobody reads `stream` any more, send what is still to be written nowhere.

    Otherwise Python fails once more on leaving, with an exit code of its own.
    """
    try:
        stream.flush()
    except OSError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())


def main(argv=None):
    # On Windows, Ctrl-Break, which is also sent to stop a group of processes, stops veto as Ctrl-C does.
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    # File names that are not UTF-8 must not crash the report. On Windows a pipe would also get the ANSI code
    # page of the computer, while whoever reads it expects UTF-8.
    encoding = "utf-8" if os.name == "nt" else None  # None: as it is
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a caller of main() may have put something else there
            stream.reconfigure(encoding=encoding, errors="backslashreplace")
    args = parse(argv)
    try:
        code = _run(args)
    except BaseException:  # not even the report could be written
        code = 2
    _to_nowhere_if_gone(sys.stdout)
    _to_nowhere_if_gone(sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
