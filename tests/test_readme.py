"""README.md and README.zh-CN.md are what a new user follows: what they say veto takes has to be what
veto.py takes, and their walkthrough has to work, pasted block by block, from an empty folder.

The blocks of the walkthrough carry a comment "<!-- walkthrough: <stage> [<CLI>] -->" above them, those for
Windows PowerShell a comment "<!-- windows: <stage> -->". No real model and no Orca is reached: PATH holds a
stand-in for one company's CLI and what it needs."""

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import tomllib
import unittest
from pathlib import Path
from typing import NamedTuple
from unittest import mock

import helpers
import veto
import vetolib
from stand_ins import quiet
from vetolib import agents, config, leaks
from vetolib.repo import Repo
from vetolib.state import State

REPO = helpers.SKILL.parents[1]
READMES = ("README.md", "README.zh-CN.md")
DOCS = (*READMES, "CHANGELOG.md")
OLLAMA = "http://127.0.0.1:11434/v1"  # where Ollama listens unless it is told otherwise
# The stages of the walkthrough, in the order they are pasted. "config" is one block for each CLI.
STAGES = ["helper", "project", "preview", "config", "install", "lock", "tests", "plan", "start", "merge", "allow",
          "review", "release", "cleanup", "uninstall", "keep"]

FENCE = re.compile(r"^(?:<!-- walkthrough: ([a-z]+)(?: (claude|codex))? -->\n)?```([a-z]*)\n(.*?)^```\n",
                   re.MULTILINE | re.DOTALL)
# The blocks for native Windows, which the walkthrough of the other systems does not paste.
WINDOWS_FENCE = re.compile(r"^<!-- windows: ([a-z]+) -->\n```([a-z]*)\n(.*?)^```\n", re.MULTILINE | re.DOTALL)
WINDOWS_STAGES = ["clone", "copy", "helper", "lock", "keep"]
POWERSHELL = shutil.which("powershell") if helpers.WINDOWS else None  # Windows PowerShell
PLACEHOLDER = re.compile(r"<[^<>\n]*>")  # "<branch>", "<原话>"
OPTIONAL = re.compile(r"\[[^\[\]]*\]")  # "[<branch>]"
SEPARATORS = {"&&", "||", ";", "|", "&"}
CONFIG = re.compile(r"^cat > \.shared_agent/config\.toml <<'EOF'\n(.*?\n)EOF\n", re.MULTILINE | re.DOTALL)
NOT_AN_OPTION = {"--y"}  # named to say that it is not --yes
WAIT = 120  # seconds after which a block of the walkthrough is given up
DONE = "--- the block is done ---"
NOT_OF_THIS_SESSION = ("ORCA_", "CLAUDE", "ANTHROPIC_")  # of the session that runs the tests

# A claude or codex that answers at once and notes how it was asked.
CLI = r'''
import json, sys
from pathlib import Path

name, args = Path(__file__).name, sys.argv[1:]
prompt = sys.stdin.read()
with open(Path(__file__).with_name("calls.jsonl"), "a") as log:
    log.write(json.dumps({"cli": name, "args": args, "prompt": prompt}) + "\n")
advice = "Advice from the stand-in %s.\n" % name
if name == "codex":
    Path(args[args.index("-o") + 1]).write_text(advice)
else:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": advice}))
'''


class Block(NamedTuple):
    """One fenced block. stage and cli are "" for a block that the walkthrough does not have."""

    stage: str
    cli: str
    language: str
    text: str


def read(name):
    return (REPO / name).read_text(encoding="utf-8")


def blocks(name):
    return [Block(*found) for found in FENCE.findall(read(name))]


def windows_blocks(name):
    """The blocks for native Windows as (stage, language, text), in the order of the file."""
    return WINDOWS_FENCE.findall(read(name))


def spans(name):
    """What is written as code outside the blocks."""
    return re.findall(r"`([^`\n]+)`", FENCE.sub("", read(name)))


def shell_lines(code):
    """The lines of a shell block as commands: without the bodies of heredocs, continued lines joined."""
    lines, end = [], None
    for line in code.splitlines():
        if end is not None:
            if line == end:
                end = None
            continue
        if lines and lines[-1].endswith("\\"):
            lines[-1] = lines[-1][:-1] + line
        else:
            lines.append(line)
        heredoc = re.search(r"<<-?\s*'?(\w+)'?", lines[-1])
        if heredoc:
            end = heredoc[1]
    return lines


def calls(line):
    """The arguments of every call of veto in a shell line or a span: "veto ..." or "python3 .../veto.py
    ...". A <placeholder> is read as X. The line that defines the function veto is not a call."""
    lexer = shlex.shlex(PLACEHOLDER.sub("X", line), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    commands, command = [], []
    for word in [*lexer, ";"]:
        if word not in SEPARATORS:
            command.append(word)
        elif command:
            commands.append(command)
            command = []
    for words in commands:
        if words[0] == "veto" and not words[1:2] == ["()"]:
            yield words[1:]
        elif words[0] == "python3" and len(words) > 1 and words[1].endswith("veto.py"):
            yield words[2:]


def pasted(name):
    """The calls of veto in the shell blocks of `name`, bash and PowerShell: what a user copies."""
    return [args for block in blocks(name) if block.language in ("bash", "powershell")
            for line in shell_lines(block.text) for args in calls(line)]


def mentioned(name):
    """The calls of veto in the spans and in the other blocks of `name`. Optional [parts] and "..." are
    left out: a mention may name a command without all it needs."""
    texts = spans(name) + [line for block in blocks(name) if block.language != "bash"
                           for line in block.text.splitlines() if line.startswith("veto ")]
    found = []
    for text in texts:
        if text.startswith(("veto ", "python3 ")):
            while OPTIONAL.search(text):
                text = OPTIONAL.sub("", text)
            found += calls(text.replace("...", ""))
    return found


def command_of(args):
    """The command that a call names, after the global option -C."""
    return next(iter(args[2:] if args[:1] == ["-C"] else args), None)


def refusal(args):
    """What the parser of veto.py says against `args`, or None if it takes them."""
    said = io.StringIO()
    with contextlib.redirect_stderr(said):
        try:
            veto.parse(args)
        except SystemExit:
            return said.getvalue()
    return None


def subcommands():
    """{command: its options}, from the parser of veto.py."""
    with mock.patch.object(argparse.ArgumentParser, "parse_args", lambda parser, *args: parser):
        parser = veto.parse([])
    [choices] = [action.choices for action in parser._actions if isinstance(action, argparse._SubParsersAction)]
    return {name: {option for action in sub._actions for option in action.option_strings} - {"-h", "--help"}
            for name, sub in choices.items()}


class Readmes(helpers.TestCase):
    def test_each_links_the_other_at_the_top(self):
        for name, link in (("README.md", "[简体中文](README.zh-CN.md)"), ("README.zh-CN.md", "[English](README.md)")):
            with self.subTest(name):
                self.assertIn(link, read(name).split("\n")[:5])

    def test_every_block_is_read(self):
        for name in READMES:
            with self.subTest(name):
                text = read(name)
                self.assertEqual(len(re.findall(r"(?m)^```", text)), 2 * len(blocks(name)))
                self.assertEqual(text.count("<!-- walkthrough"), sum(1 for block in blocks(name) if block.stage))

    def test_the_blocks_for_windows_are_the_same_in_both_languages(self):
        for name in READMES:
            with self.subTest(name):
                self.assertEqual([stage for stage, _, _ in windows_blocks(name)], WINDOWS_STAGES)
                self.assertEqual(read(name).count("<!-- windows:"), len(WINDOWS_STAGES))
                for stage, language, text in windows_blocks(name):
                    self.assertEqual(language, "powershell", stage)
                    # Windows PowerShell takes none of these of bash, and Windows often has no python3.
                    self.assertNotRegex(text, r"(?m)&&|<<|\\$|python3", stage)
        self.assertEqual(windows_blocks("README.md"), windows_blocks("README.zh-CN.md"))

    def test_every_call_of_veto_is_taken_by_its_parser(self):
        known = subcommands()
        for name in READMES:
            self.assertTrue(pasted(name), name)
            for args in pasted(name):
                with self.subTest(name, call=args):
                    self.assertIsNone(refusal(args))
            for args in mentioned(name):
                command = command_of(args)
                if command == "X":  # the general form, "veto.py -C <repo> <command>"
                    continue
                with self.subTest(name, call=args):
                    self.assertIn(command, known)
                    self.assertLessEqual({word for word in args if word.startswith("--")}, known[command])
                    self.assertIn("required", refusal(args) or "required")
            for span in spans(name):
                if span.startswith("--"):
                    with self.subTest(name, span=span):
                        options = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", span)) - NOT_AN_OPTION
                        self.assertLessEqual(options, set().union(*known.values()))

    def test_every_command_and_option_is_documented(self):
        known = subcommands()
        options = set().union(*known.values()) | {"-C"}
        for name in READMES:
            with self.subTest(name):
                self.assertEqual({command_of(args) for args in pasted(name) + mentioned(name)} - {"X"}, set(known))
                rows = [line for line in read(name).split("\n") if line.startswith("| `veto ")]
                self.assertEqual({found for row in rows for found in re.findall(r"`veto ([a-z]+)", row)}, set(known))
                words = " ".join(spans(name) + [block.text for block in blocks(name)])
                self.assertEqual({option for option in options if re.search(r"%s(?![\w-])" % option, words)}, options)

    def test_both_languages_show_the_same_commands(self):
        def shape(name):
            found = []
            for args in pasted(name) + mentioned(name):
                free = {number + 1 for number, word in enumerate(args)
                        if word in ("--said", "--item", "--name", "--feature")}  # words that may be translated
                found.append(tuple("…" if number in free else word for number, word in enumerate(args)))
            return sorted(found)

        self.assertEqual(shape("README.md"), shape("README.zh-CN.md"))
        self.assertEqual([(block.stage, block.cli, block.language) for block in blocks("README.md")],
                         [(block.stage, block.cli, block.language) for block in blocks("README.zh-CN.md")])

    def test_the_settings_shown_work_and_name_one_company_each(self):
        for name in READMES:
            clis = []
            for block in blocks(name):
                for text in CONFIG.findall(block.text):
                    with self.subTest(name, cli=block.cli):
                        project = self.project(door=False)
                        project.write(config.PATH, text)
                        settings = config.load(project.repo())
                        self.assertEqual({a.agent for a in settings.writers + settings.advisers}, {block.cli})
                        self.assertTrue(settings.test)
                        clis.append(block.cli)
            self.assertEqual(clis, ["claude", "codex"], name)

    def test_the_writers_and_advisers_shown_for_an_existing_project_work_there(self):
        kept = 'base = "main"\ntest = ["make test"]\ntest_minutes = 10\nlanguage = "English"\n'
        shown = {name: [block.text for block in blocks(name) if block.language == "toml"] for name in READMES}
        self.assertEqual(*([tomllib.loads(text) for text in shown[name]] for name in READMES))
        templates = {(base, variable) for _, _, base, variable, _ in agents.TEMPLATES}  # what veto panel offers
        for name in READMES:
            modes, one_company = set(), []
            for number, tables in enumerate(shown[name], 1):
                with self.subTest(name, block=number):
                    project = self.project(door=False)
                    project.write(config.PATH, kept + tables)  # the project's own settings stay
                    settings = config.load(project.repo())
                    self.assertEqual(settings.test, ["make test"])
                    rows = settings.writers + settings.advisers
                    modes |= {row.mode for row in rows}
                    self.assertLessEqual({(row.api_base, row.api_key_env) for row in rows if row.mode == "api"},
                                         templates)
                    if {row.agent for row in rows} <= {"claude", "codex"}:
                        one_company.append({row.agent for row in rows})
            self.assertEqual(modes, {"cli", "command", "api"}, name)  # every way of reaching an AI is shown
            self.assertEqual(one_company, [{"claude"}, {"codex"}], name)  # for one subscription only

    def test_all_ten_known_limitations_are_there(self):
        for name, heading in zip(READMES, ("## Known limitations", "## 已知限制")):
            with self.subTest(name):
                section = read(name).split("\n%s\n" % heading)[1].split("\n## ")[0]
                self.assertEqual(re.findall(r"(?m)^(\d+)\. ", section), [str(n) for n in range(1, 11)])

    def test_the_links_lead_somewhere(self):
        for name in DOCS:
            headings = {re.sub(r"[^\w\- ]", "", line.lstrip("# ").lower()).replace(" ", "-")
                        for line in FENCE.sub("", read(name)).split("\n") if line.startswith("#")}
            for target in re.findall(r"\]\(([^)\s]+)\)", read(name)):
                with self.subTest(name, target=target):
                    if target.startswith("#"):
                        self.assertIn(target[1:], headings)
                    elif not target.startswith("https://"):
                        self.assertTrue((REPO / target).is_file())

    def test_nothing_private_is_in_them(self):
        for name in DOCS:
            text = read(name)
            # The panel and a local Ollama are on this computer: its own address says nothing private.
            elsewhere = text.replace(OLLAMA, "").replace("127.0.0.1", "")
            with self.subTest(name):
                self.assertNotRegex(text, r"/home/|/Users/|[A-Za-z]:\\Users\\")
                self.assertNotRegex(elsewhere, r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")  # an IPv4 address
                self.assertNotRegex(elsewhere, r"localhost|://[^/\s]*:\d")
                self.assertEqual([line for line in text.encode().split(b"\n") if leaks._kind_of_line(line)], [])
                for address in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text):
                    self.assertTrue(address.endswith("@example.com"), address)

    def test_the_changelog_has_every_version_the_newest_first(self):
        text = read("CHANGELOG.md")
        versions = re.findall(r"(?m)^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", text)
        self.assertEqual(len(versions), len(re.findall(r"(?m)^## ", text)), "a heading of another form")
        self.assertEqual(versions, sorted(versions, key=lambda v: [int(n) for n in v.split(".")], reverse=True))
        self.assertLessEqual({"0.1.0", "0.2.0", "0.3.0", vetolib.VERSION}, set(versions))


class Shell:
    """One bash that runs blocks one after another, as someone pasting them into a terminal would."""

    def __init__(self, case, cwd, env):
        self.case, self.file = case, case.folder / "block.sh"
        self.process = subprocess.Popen(["bash", "--noprofile", "--norc"], cwd=cwd, env=env, encoding="utf-8",
                                        errors="replace", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT)
        case.addCleanup(self.close)
        self.process.stdin.write("set -e\n")  # a command that fails ends it, and with that the test

    def run(self, text):
        """Run one block. Returns what it printed."""
        self.file.write_text(text, encoding="utf-8")
        self.process.stdin.write(". %s\nprintf '\\n%%s\\n' %s\n" % (shlex.quote(str(self.file)), shlex.quote(DONE)))
        self.process.stdin.flush()
        watchdog = threading.Timer(WAIT, self.process.kill)
        watchdog.start()
        said = []
        try:
            for line in iter(self.process.stdout.readline, ""):
                if line == DONE + "\n":
                    return "".join(said)
                said.append(line)
        finally:
            watchdog.cancel()
        self.case.fail("this block did not get to its end:\n%s--- it printed:\n%s" % (text, "".join(said)))

    def close(self):
        self.process.kill()
        self.process.wait()
        with contextlib.suppress(OSError):
            self.process.stdin.close()
        self.process.stdout.close()


@unittest.skipIf(helpers.WINDOWS, "a walkthrough for bash; WindowsNewbie pastes the blocks for Windows")
class Newbie(helpers.TestCase):
    """The walkthrough of a README in a new home folder that holds nothing but veto: Git knows no name
    there yet, and only one company's CLI is installed."""

    def test_the_english_walkthrough_with_claude_only(self):
        self.walk("README.md", "claude")

    def test_the_chinese_walkthrough_with_codex_only(self):
        self.walk("README.zh-CN.md", "codex")

    def walk(self, readme, cli):
        # As on many computers, there is a space in every path: home, the programs and Python itself.
        home, tools = self.folder / "a home", self.folder / "the programs"
        python = self.folder / "their Python" / "python3"
        for folder in (home, tools, python.parent):
            folder.mkdir()
        python.symlink_to(sys.executable)
        spaced = mock.patch.object(sys, "executable", str(python))  # this Python, as if it were there
        spaced.start()
        self.addCleanup(spaced.stop)
        (home / "agent-veto").symlink_to(REPO)  # where "git clone" would have put it
        for name in ("bash", "sh", "git", "cat", "grep", "tr", "mkdir"):
            (tools / name).symlink_to(shutil.which(name))
        (tools / "python3").symlink_to(sys.executable)
        # A "#!" line cannot name a path with a space, so the stand-in takes the python3 that PATH has.
        (tools / cli).write_text("#!/usr/bin/env python3\n" + CLI)
        (tools / cli).chmod(0o755)
        env = {name: value for name, value in os.environ.items() if not name.startswith(NOT_OF_THIS_SESSION)}
        env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), PATH=str(tools),
                   AGENT_VETO_RELEASES_URL="")
        demo = home / "demo"

        def git(*args, ok=True):
            done = subprocess.run(["git", *args], cwd=demo, env=env, encoding="utf-8", capture_output=True)
            if ok:
                self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.rstrip("\n")

        def runs():
            return len(list((demo / ".shared_agent" / "logs").glob("*.log")))

        def asked():
            path = tools / "calls.jsonl"
            return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

        found = [block for block in blocks(readme) if block.stage and block.cli in ("", cli)]
        # Uninstalling is written above the tutorial, where nobody has to open anything to read its warning:
        # its blocks stand first in the file and are pasted last.
        walkthrough = sorted(found, key=lambda block: block.stage in ("uninstall", "keep"))
        self.assertEqual([block.stage for block in walkthrough], STAGES)
        text = {block.stage: block.text for block in walkthrough}
        shell = Shell(self, home, env)

        self.assertIn("git version ", shell.run(text["helper"]))
        shell.run(text["project"])  # an empty folder, a name for Git and the first commit
        self.assertEqual(git("rev-list", "--count", "main"), "1")

        self.assertIn("Nothing was changed. Run veto init --yes", shell.run(text["preview"]))
        self.assertFalse((demo / ".shared_agent").exists())
        self.assertFalse((demo / ".git" / "hooks" / "reference-transaction").exists())

        shell.run(text["config"])
        settings = config.load(Repo(demo))
        self.assertEqual({a.agent for a in settings.writers + settings.advisers}, {cli})
        self.assertIn("door: locked", shell.run(text["install"]))

        start = git("rev-parse", "main")
        self.assertIn("agent-veto: no approval for main", shell.run(text["lock"]))
        self.assertEqual(git("rev-parse", "main"), start)
        self.assertEqual(git("status", "--porcelain"), "")

        self.assertIn("FAILED (failures=1)", shell.run(text["tests"]))  # a broken change does not pass
        self.assertEqual(git("status", "--porcelain"), "")
        self.assertEqual(git("worktree", "list", "--porcelain").count("worktree "), 1)

        out = shell.run(text["plan"])
        self.assertIn("door: locked", out)
        self.assertIn("Advice from the stand-in %s." % cli, out)

        self.assertIn("v0.1.0 has started", shell.run(text["start"]))

        self.assertIn("subtract: in\n", shell.run(text["merge"]))
        self.assertIn("def sub(a, b):", git("show", "main:calc.py"))
        self.assertEqual(runs(), 1)  # the batch of that one branch

        self.assertIn("Let in on the owner's word, without a test run", shell.run(text["allow"]))
        self.assertEqual(git("status", "--porcelain"), "")
        self.assertEqual(runs(), 1)  # nothing has tested the owner's edit

        out = shell.run(text["review"])
        self.assertIn("Release preview of v0.1.0: main is at %s." % git("rev-parse", "main")[:12], out)
        self.assertIn("Tests: passed on ", out)
        said = next(shlex.split(line)[-1] for line in shell_lines(text["allow"]) if "--said" in line)
        self.assertIn('the owner\'s own change: the owner said "%s"' % said, out)
        self.assertEqual(runs(), 2)  # the list was made after a test run of the untested edit
        self.assertEqual(git("tag"), "")

        self.assertIn("v0.1.0 is released", shell.run(text["release"]))
        self.assertEqual(git("cat-file", "-t", "refs/tags/v0.1.0"), "tag")
        self.assertEqual(git("rev-parse", "v0.1.0^{commit}"), git("rev-parse", "main"))
        self.assertEqual(runs(), 2)

        shell.run(text["cleanup"])
        self.assertEqual(git("branch", "--format=%(refname:short)"), "main")

        self.assertIn(".shared_agent stays", shell.run(text["uninstall"]))
        self.assertEqual(git("status", "--porcelain"), "?? .shared_agent/")  # as the README warns
        self.assertTrue((demo / ".shared_agent" / "looks" / "v0.1.0" / "code-1.md").is_file())
        self.assertEqual(git("config", "--get", "agent-veto.base", ok=False), "")
        self.assertFalse((demo / ".git" / "hooks" / "reference-transaction").exists())
        self.assertFalse((demo / ".git" / "agent-veto").exists())

        # Keeping .shared_agent/ ignored, where info/exclude ends without a new line: pasted in the project
        # and in a linked worktree of it, where .git is a file.
        (demo / "x.log").write_text("")
        git("worktree", "add", "--quiet", "--detach", "../other")
        for place in ("demo", "other"):
            with self.subTest(pasted_in=place):
                (demo / ".git" / "info" / "exclude").write_text("*.log")
                shell.run("cd ../%s\n%s" % (place, text["keep"]))
                self.assertEqual(git("status", "--porcelain"), "")  # .shared_agent/ and x.log both ignored

        # Two looks, at the plan and at the code, both by the one CLI there is, with the adviser's model.
        self.assertEqual([call["cli"] for call in asked()], [cli, cli])
        for call in asked():
            self.assertIn(settings.advisers[0].model, call["args"])
            self.assertIn("Write in %s" % settings.language, call["prompt"])


@unittest.skipUnless(POWERSHELL, "the blocks for Windows are pasted into Windows PowerShell")
class WindowsNewbie(helpers.TestCase):
    """The blocks for native Windows, pasted into Windows PowerShell by a user with a space and Chinese
    characters in the name of their home folder."""

    def test_the_english_blocks_with_claude_only(self):
        self.walk("README.md", "claude")

    def test_the_chinese_blocks_with_codex_only(self):
        self.walk("README.zh-CN.md", "codex")

    def walk(self, readme, cli):
        text = {stage: code for stage, _, code in windows_blocks(readme)}
        bash = [block for block in blocks(readme) if block.language == "bash"]
        # What the README shows for bash that works in PowerShell too: the owner's own change and uninstalling.
        allow = next(block.text for block in bash if block.text.startswith("veto allow --said"))
        uninstall = next(block.text for block in bash if block.stage == "uninstall")

        home, tools = self.folder / "my home 我的主页", self.folder / "the programs"
        project, origin = home / "my demo 项目", self.folder / "origin"
        for folder in (project, tools):
            folder.mkdir(parents=True)
        quiet(tools, cli)  # the one CLI there is: veto init only looks for it

        # "git clone" goes nowhere: Git takes the address in the README for a repository in this folder.
        shutil.copytree(REPO / "skills", origin / "skills", ignore=shutil.ignore_patterns("__pycache__"))
        address = re.search(r"git clone (\S+)", text["clone"])[1]
        (home / ".gitconfig").write_text('[user]\n\tname = Demo Owner\n\temail = owner@example.com\n'
                                         '[url "%s"]\n\tinsteadOf = %s\n' % (origin.as_posix(), address),
                                         encoding="utf-8")
        system = Path(os.environ.get("SYSTEMROOT", "")) / "System32"
        path = (tools, Path(sys.executable).parent, Path(shutil.which("git")).parent, system,
                Path(POWERSHELL).parent)
        # PSModulePath of a newer PowerShell, which may be running the tests, would mislead Windows PowerShell.
        env = {name: value for name, value in os.environ.items()
               if not name.startswith(NOT_OF_THIS_SESSION) and name != "PSMODULEPATH"}
        env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                   PATH=os.pathsep.join(map(str, path)), GIT_ALLOW_PROTOCOL="file", AGENT_VETO_RELEASES_URL=" ")

        def git(*args, cwd=project, ok=True):
            done = subprocess.run(["git", *args], cwd=cwd, env=env, encoding="utf-8", errors="replace",
                                  capture_output=True)
            if ok:
                self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.rstrip("\n")

        def paste(code, cwd=project):
            """Run `code` in Windows PowerShell. Returns what it printed."""
            script = self.folder / "block.ps1"
            # The BOM has Windows PowerShell read the script as UTF-8, not in the code page of the computer.
            script.write_text(code, encoding="utf-8-sig")
            done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                   "-File", str(script)], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=WAIT)
            return (done.stdout + done.stderr).decode("utf-8", "replace")

        def veto_in_powershell(code):
            return paste(text["helper"] + code)  # the short name veto, defined in the window before

        git("init", "--quiet", "-b", "main", cwd=origin)
        git("add", "-A", cwd=origin)
        git("commit", "--quiet", "-m", "veto", cwd=origin)

        paste(text["clone"], cwd=home)
        paste(text["copy"], cwd=home)
        for skill in (home / "agent-veto" / "skills" / "agent-veto", home / ".claude" / "skills" / "agent-veto"):
            self.assertTrue((skill / "SKILL.md").is_file(), skill)
        out = paste(text["helper"], cwd=home)
        self.assertIn("Python 3.", out)
        self.assertIn("git version ", out)

        # The user's project: the README takes them to its folder.
        test = "import unittest\n\n\nclass Demo(unittest.TestCase):\n    def test_demo(self):\n        pass\n"
        (project / "test_demo.py").write_text(test, encoding="utf-8")
        git("init", "--quiet", "-b", "main")
        git("add", "-A")
        git("commit", "--quiet", "-m", "Start")
        start = git("rev-parse", "main")

        out = veto_in_powershell(text["lock"])
        self.assertIn("Nothing was changed. Run veto init --yes", out)
        self.assertRegex(out, r"(?m)^agent-veto: no approval for main")
        self.assertIn("door: locked", out)
        self.assertEqual(git("rev-parse", "main"), start)
        self.assertEqual(git("status", "--porcelain"), "")
        settings = config.load(Repo(project))
        self.assertEqual({a.agent for a in settings.writers + settings.advisers}, {cli})

        git("checkout", "--quiet", "-b", "side")
        (project / "side.txt").write_text("side\n", encoding="utf-8")
        git("add", "-A")
        git("commit", "--quiet", "-m", "Side")
        git("checkout", "--quiet", "main")
        self.assertIn("agent-veto: no approval for main", paste("git merge side\n"))  # a direct merge too
        self.assertEqual(git("rev-parse", "main"), start)
        git("reset", "--quiet", "--hard")  # Git had written the files of the merge before it was refused

        (project / "test_demo.py").write_text(test + "# mine\n", encoding="utf-8")
        self.assertIn("Let in on the owner's word", veto_in_powershell(allow))
        self.assertEqual(State(Repo(project)).entries()[-1]["owner"], shlex.split(allow)[-1])  # word for word
        self.assertNotEqual(git("rev-parse", "main"), start)
        self.assertEqual(git("status", "--porcelain"), "")

        self.assertIn(".shared_agent stays", veto_in_powershell(uninstall))
        self.assertEqual(git("status", "--porcelain"), "?? .shared_agent/")  # as the README warns
        self.assertEqual(git("config", "--get", "agent-veto.base", ok=False), "")
        self.assertFalse((project / ".git" / "hooks" / "reference-transaction").exists())
        self.assertFalse((project / ".git" / "agent-veto").exists())

        (project / "x.log").write_text("", encoding="utf-8")
        (project / ".git" / "info" / "exclude").write_text("*.log", encoding="utf-8")  # no new line at the end
        paste(text["keep"])
        self.assertEqual(git("status", "--porcelain"), "")  # .shared_agent/ and x.log both ignored


if __name__ == "__main__":
    unittest.main()
