"""agent-veto: the one entry point. Exit codes: 0 done, 1 sent back, 2 somebody has to act.

Each command is a module in vetolib with run(repo, args) returning 0 or 1; init and uninstall
are both in vetolib/install.py. args has .command, .repository and:
    init, uninstall:  .yes (bool)
    merge:            .branches (list of names, possibly empty)
    allow:            .branch (name or None), exactly one of .item (str) and .said (str), and .outside (bool)
    status:           nothing more

This file keeps to old syntax so that an old Python can still say what is wrong.
"""

import sys

if sys.version_info < (3, 11):
    sys.stderr.write("veto needs Python 3.11 or newer, and this is Python %d.%d.\n" % sys.version_info[:2])
    sys.exit(2)

sys.dont_write_bytecode = True  # leave no __pycache__ in the installed skill

# Everything is imported before a command starts: `veto merge` may be updating these very files.
import argparse
import importlib
import traceback

from vetolib import door
from vetolib.repo import Attention, Repo
from vetolib.state import State


def parse(argv):
    # A shortened option is not the option: --y must not pass for --yes.
    exact = {"allow_abbrev": False}
    parser = argparse.ArgumentParser(prog="veto", description="Only tested changes get into the main branch.",
                                     **exact)
    parser.add_argument("-C", dest="repository", metavar="REPOSITORY", default=".",
                        help="the repository to work on (default: the current folder)")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    for name, text in (("init", "list what installing would change"), ("uninstall", "list what would be removed")):
        commands.add_parser(name, help=text, **exact).add_argument("--yes", action="store_true", help="do it")
    merge = commands.add_parser("merge", help="test branches as one batch and let in the good ones", **exact)
    merge.add_argument("branches", nargs="*", metavar="branch")
    allow = commands.add_parser("allow", help="let in without tests, on the owner's word", **exact)
    allow.add_argument("branch", nargs="?", help="leave out for the owner's own work on the main branch")
    word = allow.add_mutually_exclusive_group(required=True)
    word.add_argument("--item", metavar="N", help="the Orca item that holds the owner's answer")
    word.add_argument("--said", metavar="TEXT", help="the owner's own words")
    allow.add_argument("--outside", action="store_true",
                       help="claim the commits that are on the main branch without having come through the door")
    commands.add_parser("status", help="the door, the queue and what to do next", **exact)
    return parser.parse_args(argv)


def _check_door(repo, command):
    """door.check(), telling about every hook that had to be put back."""
    written = []
    try:
        door.check(repo, State(repo), written)
    except Attention:
        # status goes on: it says what is wrong with each place, along with everything else.
        if command != "status" or repo.base is None:
            raise
    finally:
        for place in written:
            sys.stderr.write("veto: the hook at %s was missing or not as it should be, and has been written "
                             "again. Something had removed or changed it: tell the owner.\n" % place)


def main(argv=None):
    args = parse(argv)
    # File names that are not UTF-8 must not crash the report.
    sys.stdout.reconfigure(errors="backslashreplace")
    try:
        installing = args.command in ("init", "uninstall")
        command = importlib.import_module("vetolib." + ("install" if installing else args.command))
        repo = Repo(args.repository)
        if not installing:
            _check_door(repo, args.command)
        code = command.run(repo, args)
        if code not in (0, 1):
            raise ValueError("%s.run returned %r, not 0 or 1" % (command.__name__, code))
        sys.stdout.flush()
        return code
    except Attention as attention:
        sys.stderr.write("veto: %s\n" % attention)
        return 2
    except BaseException:  # never 1: that would blame a change for a fault of veto's own
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())
