"""veto init and veto uninstall (handbook 4.6).

Every change is written down in installed.json before it is made, and every step looks at what
is there first, so that a run that was cut off is finished by running it again.

In safe mode (handbook 4.8) `veto init --yes` needs the owner's word, and ends it when the door,
the record, the queue, the settings and the main branch are all in order.
"""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from vetolib import agents, config, door, osutil, owner, proc, safe_mode
from vetolib.repo import Attention, Repo
from vetolib.state import State, remove_temporary_files, replace_file

EXCLUDED = (".shared_agent/", ".worktrees/")
BEFORE = ".before-veto"
# The models that veto init names for the two tools it knows well: (the one that writes, the one that advises).
MODELS = {"claude": ("claude-sonnet-5-6", "claude-opus-5-6"), "codex": ("gpt-6.3-astra", "gpt-6.3-astra")}


def run(repo, args):
    return _init(repo, args) if args.command == "init" else _uninstall(repo, args.yes)


# --- small helpers for the owner's files


def _read(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write(path, data):
    """Replace the owner's file `path` as a whole, through a symbolic link, keeping its mode."""
    path = Path(os.path.realpath(path))
    replace_file(path, data, path.stat().st_mode & 0o7777 if path.exists() else None)


def _local_base(repo):
    found = repo.git("config", "--local", "--get", "agent-veto.base", ok=False)
    return found.stdout.rstrip("\n") if found.returncode == 0 else None


def _before(place):
    return place.with_name(place.name + BEFORE)


def _restore(before, place, target):
    """Give the earlier hook `before` its old name `target` back, in place of veto's at `place`."""
    if target.name != place.name:  # spelled otherwise: Windows would keep the spelling of the file it replaces
        osutil.unlink(place, missing_ok=True)
    osutil.replace(before, target)


def _exclude_file(repo):
    return repo.common / "info" / "exclude"


def _recorded_as(hooks, place):
    """The name under which `hooks`, as installed.json has them, holds the file `place`, however either is
    spelled; None if it does not."""
    if str(place) in hooks:
        return str(place)
    wanted = osutil.path_key(place)
    return next((name for name in hooks if osutil.path_key(name) == wanted), None)


# --- what init finds


def _base_branch(repo):
    """The branch to protect: the one already chosen, or the most likely one."""
    chosen = None  # where the name was set
    if repo.base is not None:
        name, chosen = repo.base, "git config agent-veto.base"
    elif (repo.root / config.PATH).exists():
        name, chosen = config.load(repo).base, "%s: base" % config.PATH
    else:
        remote = repo.git("symbolic-ref", "-q", "refs/remotes/origin/HEAD", ok=False).stdout.strip()
        current = repo.git("symbolic-ref", "-q", "--short", "HEAD", ok=False).stdout.strip()
        candidates = (remote.removeprefix("refs/remotes/origin/"), "main", "master", current)
        name = next((c for c in candidates if c and repo.branch_tip(c)), None)
    if name is not None and repo.branch_tip(name):
        return name
    if not repo.git("rev-list", "--max-count=1", "--all"):
        raise Attention("this repository has no commit yet. Make a first commit, then run veto init again.")
    if name is None:
        raise Attention("veto cannot tell which branch to protect. Check it out in %s, then run veto init "
                        "again." % repo.root)
    raise Attention('%s is "%s", and there is no branch of exactly that name. Create it, or write the name '
                    "of a branch there, then run veto init again." % (chosen, name))


def _uses_pytest(root):
    if any((root / name).is_file() for name in ("pytest.ini", "conftest.py", "tests/conftest.py")):
        return True
    for name, mark in (("pyproject.toml", rb"\[tool\.pytest|[\"']pytest\b"), ("setup.cfg", rb"\[tool:pytest\]"),
                       ("tox.ini", rb"\[pytest\]")):
        if re.search(mark, _read(root / name) or b""):
            return True
    return False


def _python(root):
    """How a test command calls Python: "python3"; on Windows "python", the launcher "py -3" or "python3",
    whichever shows that it runs code, or None if none does. "python3" there is often the Microsoft Store's
    stand-in, which only says how to install it, and a stand-in may even end well without doing anything."""
    if not osutil.WINDOWS:
        return "python3"
    for command in (("python",), ("py", "-3"), ("python3",)):
        try:
            done = proc.captured([*command, "-c", "print(6*7)"], cwd=root, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode == 0 and done.stdout.strip() == b"42":
            return " ".join(command)
    return None


def _detect_tests(root, trouble=None):
    """(setup, test) commands, for the few common kinds of project. [] and [] when unsure. What stands in the
    way of a test command is added to the list `trouble`."""
    setup, test = [], []
    try:
        script = json.loads(_read(root / "package.json") or b"{}")["scripts"]["test"]
    except (ValueError, KeyError, TypeError):
        script = None
    if isinstance(script, str) and script.strip() and "Error: no test specified" not in script:
        managers = (("pnpm-lock.yaml", "pnpm install --frozen-lockfile", "pnpm test"),
                    ("yarn.lock", "yarn install --frozen-lockfile", "yarn test"),
                    ("bun.lock", "bun install --frozen-lockfile", "bun run test"),
                    ("bun.lockb", "bun install --frozen-lockfile", "bun run test"),
                    ("package-lock.json", "npm ci", "npm test"))
        install, command = next(((i, c) for lock, i, c in managers if (root / lock).is_file()),
                                ("npm install", "npm test"))
        setup.append(install)
        test.append(command)
    if _uses_pytest(root):
        python = _python(root)
        if python:
            test.append("%s -m pytest -q" % python)
        elif trouble is not None:
            trouble.append("WARNING: the project uses pytest, but no working Python test runner was found (tried "
                           "python, py -3 and python3), so test gets no command for it. Add one to test in "
                           ".shared_agent/config.toml, or pytest is not run.")
    if (root / "Cargo.toml").is_file():
        test.append("cargo test")
    if (root / "go.mod").is_file():
        test.append("go test ./...")
    if any(re.search(rb"(?m)^test[ \t]*:(?![:=])", _read(root / name) or b"")
           for name in ("GNUmakefile", "makefile", "Makefile")):
        test.append("make test")
    return setup, test


def _where_to_look(repo, base):
    """(folder to look for tests in, what to say about it if that is not a checkout of `base`)."""
    missing = None
    for worktree in repo.worktrees():
        if repo.same_branch(worktree.branch, base):
            if worktree.exists:
                return worktree.path, None
            missing = worktree.path
    current = repo.git("symbolic-ref", "-q", "--short", "HEAD", ok=False).stdout.strip() or "a detached HEAD"
    why = ("is checked out at %s, which is not there" % missing) if missing else "is not checked out anywhere"
    return repo.root, "%s %s: looked at the files of %s for the tests." % (base, why, current)


def _usual_roles(tools):
    """(writer, advisers) from claude and codex, of which `tools` has at least one; each (agent, model,
    effort)."""
    writer = "claude" if "claude" in tools else "codex"
    return ((writer, MODELS[writer][0], "high"),
            [(agent, MODELS[agent][1], "high") for agent in ("codex", "claude") if agent in tools])


def _other_roles(repo, clis):
    """(writer, advisers, tools of Orca that they use) when there is no claude or codex command here: from
    what Orca can start in this repository, or from other tools. An adviser is only one that veto look
    can ask here.

    Raises:
        Attention: nothing here can write and give advice. The message says what is missing.
    """
    catalog = agents.discover_catalog(repo)
    usable = [entry for entry in catalog["installed"] if entry["where"] != "orca" or entry["can_advise_orca"]]
    advising = [entry for entry in usable if entry["can_advise_orca"] or entry["can_advise_local"]]
    known = [entry["agent"] for entry in advising if entry["agent"] in MODELS]
    if known:
        return (*_usual_roles(known), known)
    # opencode first, which also runs outside Orca, then what Orca has; antigravity last.
    order = {"opencode": 0, "opencode2": 1, "antigravity": 3}
    roles = [(entry, (entry["agent"], entry["models"][0]["id"], ""))
             for entry in sorted(usable, key=lambda entry: order.get(entry["agent"], 2)) if entry["models"]]
    advisers, families = [], set()
    for entry, role in roles:
        family = entry["agent"].rstrip("2")  # opencode and opencode2 are one tool
        if entry in advising and family not in families and len(advisers) < 2:
            advisers.append(role)
            families.add(family)
    if not advisers:
        missing = "neither the claude nor the codex command is installed"
        silent = [entry["agent"] for entry in advising if not entry["models"]]
        if silent:
            missing += ", and %s listed no model: sign in to it, or try again if Orca was slow" % " and ".join(silent)
        elif clis or usable:
            missing += (", and nothing else here can be asked for advice (found: %s): outside Orca veto look asks "
                        "only claude, codex and opencode" % ", ".join(clis or [e["agent"] for e in usable]))
        raise Attention("%s. Install claude, codex or opencode and sign in, open this repository in Orca, or write "
                        "%s yourself with a command or api_base adviser; then run veto init again."
                        % (missing, config.PATH))
    writer = next(role for _, role in roles)
    return writer, advisers, [entry["agent"] for entry, role in roles
                              if entry["where"] == "orca" and role in [writer, *advisers]]


def _new_settings(base, setup, test, writer, advisers):
    """The text of a new config.toml (handbook appendix A). Each role is (agent, model, effort)."""
    def value(item):
        return json.dumps(item, ensure_ascii=False)

    lines = [
        "base = %s  # the branch the door protects" % value(base),
        'setup = %s  # run first in a fresh checkout, e.g. ["pnpm install --frozen-lockfile"]' % value(setup),
        "test = %s  # the full test, run once for each batch; [] records every entry as untested" % value(test),
        "test_minutes = 30",
        'language = "English"  # advice is written in this; the lead changes it to the language the owner speaks',
        'secrets_ok = []  # files that may hold fake keys, e.g. ["tests/fakes/**"]',
        'generated = ["*.lock", "package-lock.json", "pnpm-lock.yaml", "dist/**"]  # skipped in code advice',
    ]
    tables = [("writers", "Who writes code. The lead uses the first one; only the owner changes it.", [writer]),
              ("advisers", "Who gives advice, in order: the next one only when the one before cannot.", advisers)]
    for name, comment, entries in tables:
        lines += ["", "# " + comment]
        for agent, model, effort in entries:
            lines += ["[[%s]]" % name, "agent = %s" % value(agent), "model = %s" % value(model),
                      *(["effort = %s" % value(effort)] if effort else []), ""]
        lines.pop()
    return "\n".join(lines) + "\n"


def _exclude_lines_for(repo, place):
    """The info/exclude patterns that keep a hook inside a worktree from looking like unsaved work."""
    real = Path(os.path.realpath(place.parent)) / place.name
    if real.is_relative_to(repo.common):
        return []
    inside = [Path(os.path.realpath(w.path)) for w in repo.worktrees() if w.exists]
    inside = [path for path in inside if real.is_relative_to(path)]
    if not inside:
        return []
    relative = real.relative_to(max(inside, key=lambda path: len(path.parts))).as_posix()
    pattern = "/" + re.sub(r"([\\*?\[\]])", r"\\\1", relative)
    return [pattern, pattern + BEFORE]


def _hook_action(repo, place):
    """What init does about one hook place: "none", "install", "update", "rename" or "owner"."""
    theirs = os.path.lexists(place) and not door.is_ours(place)
    if os.path.lexists(_before(place)):
        if theirs:
            raise Attention("%s is a hook that is not veto's, and the name %s is taken too. Put the two "
                            "together or move one away, then run veto init again." % (place, _before(place)))
        recorded = (State(repo).installed() or {}).get("hooks", {})
        name = _recorded_as(recorded, place)
        if name is None or not recorded[name].get("restore"):
            # veto's hook would run whatever has that name, and uninstalling would make it the hook.
            raise Attention("%s exists, but veto did not put it there, so it neither runs it nor takes it for "
                            "the hook that was there before. If it is that earlier hook, move it back to %s; "
                            "otherwise move it somewhere else. Then run veto init again." % (_before(place), place))
    if door._in_order(place):
        return "none"
    if not door.can_write(repo, place):
        return "owner"
    if theirs:
        return "rename" if door.can_write(repo, _before(place)) else "owner"
    return "update" if os.path.lexists(place) else "install"


@dataclass
class _Plan:
    base: str
    settings: str  # the whole text of config.toml
    write_settings: bool
    test: list
    note: "str | None"  # where the tests were looked for, when not on the main branch
    clis: list
    orca: list  # tools of Orca that the new settings use
    hooks: list  # of (place, action)
    lines: list  # for info/exclude, those that are not there yet
    trouble: list  # warnings about what was looked for and not found


def _plan(repo):
    """Look at the repository and decide what to do. Changes nothing."""
    clis = [name for name in agents.COMMANDS if proc.which(name, cwd=repo.root)]
    existing = _read(repo.root / config.PATH)
    writer, advisers, orca = None, [], []
    if existing is None:  # settings that are there may name any tool, command or API
        if "claude" in clis or "codex" in clis:
            writer, advisers = _usual_roles(clis)
        else:
            writer, advisers, orca = _other_roles(repo, clis)
    base = _base_branch(repo)
    note, trouble = None, []
    if existing is None:
        folder, note = _where_to_look(repo, base)
        setup, test = _detect_tests(folder, trouble)
        settings = _new_settings(base, setup, test, writer, advisers)
    else:
        loaded = config.load(repo)
        if loaded.base != base:
            raise Attention('%s: base is "%s" but the door protects "%s"' % (config.PATH, loaded.base, base))
        test, settings = loaded.test, existing.decode()
    places = door.hook_places(repo)
    hooks = [(place, _hook_action(repo, place)) for place in places]
    wanted = list(EXCLUDED)
    for place, action in hooks:
        if action != "owner" and door.can_write(repo, place):
            wanted += _exclude_lines_for(repo, place)
    present = {line.rstrip() for line in (_read(_exclude_file(repo)) or b"").split(b"\n")}
    lines = [line for line in dict.fromkeys(wanted) if os.fsencode(line) not in present]
    return _Plan(base, settings, existing is None, test, note, clis, orca, hooks, lines, trouble)


def _by_hand(place):
    first = ""
    if os.path.lexists(place) and not door.is_ours(place):
        first = "rename the hook there to %s, then " % _before(place).name
    executable = "" if osutil.WINDOWS else " and make it executable (chmod +x)"
    return ("veto does not write to %s (outside the repository or under version control). The owner has "
            "to %scopy %s there%s." % (place, first, door.HOOK_SOURCE, executable))


def _show(repo, plan):
    print("Found:")
    print("  main branch: %s" % plan.base)
    print("  test commands: %s" % (", ".join(plan.test) or "none"))
    if plan.note:
        print("    %s" % plan.note)
    for warning in plan.trouble:
        print("    %s" % warning)
    print("  installed CLIs: %s" % (", ".join(plan.clis) or "none"))
    if plan.orca:
        print("  agents of Orca: %s" % ", ".join(plan.orca))
    if not plan.test:
        print("\nThere is no test command. Without tests nothing checks a small change: only passwords and "
              "conflicts are looked at, and every entry is recorded as untested.")
    heading = "to be written to" if plan.write_settings else "already in, and kept as they are:"
    print("\nSettings %s %s\n" % (heading, config.PATH))
    print(plan.settings.rstrip("\n"))
    print("\nPlease check who writes and who gives advice. To change a setting, save the file yourself "
          "before --yes: a file that is there is kept.\n\nChanges:")
    if plan.write_settings:
        print("  write %s" % (repo.root / config.PATH))
    for line in plan.lines:
        print("  add the line %s to %s" % (line, _exclude_file(repo)))
    for place, action in plan.hooks:
        if action == "rename":
            print("  rename the hook %s to %s; veto's hook calls it first"
                  % (place.with_name(door.spelled(place)), _before(place).name))
        if action in ("install", "rename"):
            print("  install the hook %s" % place)
        elif action == "update":
            print("  update veto's hook %s" % place)
        elif action == "owner":
            print("  " + _by_hand(place))
    if _local_base(repo) != plan.base:
        print("  set git config agent-veto.base = %s" % plan.base)
    print("  keep veto's records in %s" % State(repo).dir)


def _record(repo, state, plan):
    """Write down what is about to be added. What was there before is not veto's to remove."""
    data = state.installed() or {}
    exclude = data.setdefault("exclude", {"lines": [], "newline": False, "created": False})
    folders = data.setdefault("folders", [])
    hooks = data.setdefault("hooks", {})

    def note_folders(path):
        for folder in path.parents:
            if not folder.exists() and str(folder) not in folders:
                folders.append(str(folder))

    if plan.lines:
        content = _read(_exclude_file(repo))
        exclude["created"] |= content is None
        exclude["newline"] |= bool(content) and not content.endswith(b"\n")
        exclude["lines"] += [line for line in plan.lines if line not in exclude["lines"]]
        note_folders(_exclude_file(repo))
    for place, action in plan.hooks:
        if action == "owner" or not door.can_write(repo, place):
            continue
        # "restore": uninstalling gives the place back to the hook that now has the name BEFORE.
        entry = hooks.setdefault(_recorded_as(hooks, place) or str(place), {"restore": False})
        if action == "rename":
            entry["restore"] = True
            if door.spelled(place) != place.name:  # as the earlier hook gets it back
                entry["name"] = door.spelled(place)
        if action != "none":
            note_folders(place)
    if _local_base(repo) != plan.base:
        data["config_newline"] = (data.get("config_newline", False)
                                  or not (repo.common / "config").read_bytes().endswith(b"\n"))
    state.save_installed(data)


def _clear_temporary_files(repo, state):
    """Remove what a cut left beside the files that veto writes. Call while holding the lock."""
    places = door.hook_places(repo) + [Path(place) for place in (state.installed() or {}).get("hooks", {})]
    folders = {place.parent for place in places if door.can_write(repo, place)}
    written = (repo.root / config.PATH, _exclude_file(repo), repo.common / "config")
    remove_temporary_files(folders | {Path(os.path.realpath(path)).parent for path in written})


def _apply(repo, state, plan):
    _record(repo, state, plan)
    if plan.lines:  # first: what is made next is hidden as soon as it is there
        content = _read(_exclude_file(repo)) or b""
        if content and not content.endswith(b"\n"):
            content += b"\n"
        _write(_exclude_file(repo), content + b"".join(os.fsencode(line) + b"\n" for line in plan.lines))
    if plan.write_settings:
        _write(repo.root / config.PATH, plan.settings.encode())
        config.load(repo)
    for place, action in plan.hooks:
        if action == "rename":
            osutil.rename(place, _before(place))
        if action in ("install", "update", "rename"):
            door.install_hook(place)
    if _local_base(repo) != plan.base:
        repo.git("config", "--local", "agent-veto.base", plan.base)


def _record_position(repo, state):
    """Note where the main branch stands, without silently accepting a change from outside."""
    if not any(entry.get("kind") in ("init", "in") for entry in state.entries()):
        state.append("init", main=repo.branch_tip(repo.base))
        return
    healed = door.settle(repo, state)
    if healed:
        print("Recorded a move of %s to %s that had not been written down." % (repo.base, healed["main"][:12]))


def verify_door(repo, state):
    """Try the door from every place that has a hook; raise Attention unless all are locked."""
    open_places = []
    for place in door.hook_places(repo):
        if not door._in_order(place):
            open_places.append(_by_hand(place) if not door.can_write(repo, place)
                               else "%s is not veto's hook. Run veto init --yes again." % place)
    worktrees = repo.worktrees()
    # Read after listing: a checkout that another veto made in between is on record by now.
    temporary = set(map(osutil.path_key, state.checkout_paths()))
    for worktree in worktrees:
        if not worktree.exists or osutil.path_key(worktree.path) in temporary:
            continue
        try:
            locked = door.probe(repo, worktree.path)
        except (OSError, Attention):
            if worktree.exists:
                raise
            continue  # removed since it was listed
        if not locked:
            open_places.append("in %s the self-test was not refused: %s can be moved from there without "
                               "an approval." % (worktree.path, repo.base))
    if open_places:
        raise Attention("the door is not locked:\n%s\nThen run veto init --yes again."
                        % "\n".join("  " + text for text in open_places))


def _init(repo, args):
    words = args.said is not None or args.item is not None
    if words and not args.yes:
        raise Attention("--said and --item pass the owner's word on to veto init --yes, to end safe mode. "
                        "Without --yes nothing is done.")
    safe = safe_mode.current(repo)
    if words:
        if safe is None:
            return _ended_already(repo, args)
        try:
            return _install(repo, args)
        except door.Outside as moved:
            raise Attention(
                "veto is still in safe mode. %s\nveto allow does not run in safe mode: %s has to be moved "
                "back first (veto status shows how). The commits can be let in after safe mode has ended."
                % (moved.facts, Repo(repo.root).base or "the main branch")) from None
        except Attention as wrong:
            raise Attention("veto is still in safe mode. %s" % wrong) from None
    if safe is not None:
        if args.yes:
            raise Attention(safe_mode.message(repo, safe))
        print("veto is in safe mode. %s veto status says why.\n" % safe_mode.door_now(repo, safe))
    if args.yes:
        return _install(repo, args)
    _show(repo, _plan(repo))
    print("\nNothing was changed. Run veto init --yes to do this." if safe is None else
          "\nNothing was changed. When the owner says so, this does it and ends safe mode: veto init --yes "
          "--said %s (or --item <n>)." % osutil.in_quotes("<the owner's exact words>"))
    return 0


def _install(repo, args):
    """veto init --yes, and the end of safe mode if the owner's word came with it."""
    words = args.said is not None or args.item is not None
    _plan(repo)  # before anything is made, so that a refusal leaves nothing behind
    with State(repo).lock(), safe_mode.shut_on_fault(repo, "init"):
        # Look again: another veto may have changed things while this one waited for the lock.
        repo = Repo(repo.root)
        state = State(repo)
        safe, answer, recorded = safe_mode.current(repo), None, False
        if words:
            if safe is None:
                return _ended_already(repo, args)
            answer = owner.read(args, repo.root)
            owner.show(answer)
            recorded = _may_end(repo, state, safe, answer)
        elif safe is not None:
            raise Attention(safe_mode.message(repo, safe))
        _clear_temporary_files(repo, state)
        plan = _plan(repo)
        _show(repo, plan)
        _apply(repo, state, plan)
        repo = Repo(repo.root)  # it has a base branch now
        state = State(repo)
        _record_position(repo, state)
        if words and not recorded:
            owner.require_unused(state, answer)  # again: what was just written down may have used it
        verify_door(repo, state)
        if words:
            waiting, gone = state.still_waiting()  # before the door is opened: after it, nothing may fail
            if not recorded:  # written first: after a cut, the same answer finds it and only deletes
                state.append("safe-mode", owner=answer.words, answer=answer.id, **safe_mode.entry(repo, safe))
            safe_mode.leave(repo)
    print("\ndoor: locked")
    if words:
        print("veto has left safe mode. %s Run veto status to see what is next." % (
            "Nothing is waiting to go in." if not waiting else
            "Waiting to go in (%d): %s." % (len(waiting), ", ".join(e["branch"] for e in waiting))))
        _print_gone(gone)
    return 0


def _print_gone(gone):
    if gone:
        print("Withdrawn, as the commit is not in the repository any more (veto merge takes them off the queue):")
        for entry in gone:
            print("  %s at %s" % (entry["branch"], entry["commit"][:12]))


def _may_end(repo, state, safe, answer):
    """Check, before anything is done, what safe mode may not be ended without: the settings, the record,
    an answer that was not used and the queue. _plan() has read the settings that are there.

    Returns:
        True if this end of safe mode is on record already: the power went before the file was deleted.
    """
    # Only a first installation that failed halfway may not have come to writing them.
    first = safe.command == "init" and not any(state.dir.glob("approvals/*.json"))
    if not first and not (repo.root / config.PATH).exists():
        raise Attention(
            "there is no %s, and veto is installed here. It does not write a new one itself, which could drop "
            "your tests without anyone saying so. Restore the old file. If there is none, show the owner the "
            "settings that veto init (without --yes) lists, save them as that file once they agree, and run "
            "this again." % config.PATH)
    _require_record(repo, state, first)
    since = safe_mode.entry(repo, safe)["since"]
    recorded = any(e["kind"] == "safe-mode" and (e.get("since"), e.get("answer"), e.get("owner"))
                   == (since, answer.id, answer.words) for e in state.entries())
    if not recorded:
        owner.require_unused(state, answer)
    try:
        for draft in state.waiting():
            if not all(isinstance(draft[name], str) for name in ("branch", "commit", "at")):
                raise ValueError("a draft without a name or a commit")
        state.still_waiting()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Attention("the queue in %s cannot be read: %s" % (state.dir / "queue", error)) from None
    return recorded


def _require_record(repo, state, first):
    """Raise Attention unless the record says where the main branch should stand. Where it stands now
    is not taken for that. `first`: a first installation, which may have no record yet."""
    path = state.dir / "log.jsonl"
    try:
        entries = state.entries()  # skips half a line, left by a power cut
    except OSError as error:
        raise Attention("the record in %s cannot be read: %s" % (path, error)) from None
    if all(isinstance(e, dict) and isinstance(e.get("kind"), str) for e in entries):
        last = next((e for e in reversed(entries) if e["kind"] in ("init", "in")), None)
        if isinstance(last.get("main") if last else None, str) or first and last is None:
            return
    base = _base_branch(repo)
    commits = repo.git("log", "-5", "--no-show-signature", "--format=%h %s", "refs/heads/" + base)
    raise Attention(
        "the record in %s does not say where %s should stand: it is missing, empty or damaged. veto does not "
        "take where %s stands now on trust. %s is at %s. The last commits on it:%s\nShow the owner. Only if "
        "they say that this is right: veto uninstall --yes, then veto init --yes, which starts a new record. "
        "What was waiting to go in has to be handed in again."
        % (path, base, base, base, repo.branch_tip(base)[:12],
           "".join("\n  " + line for line in commits.split("\n"))))


def _ended_already(repo, args):
    """--said or --item while veto is not in safe mode."""
    last = next((e for e in reversed(State(repo).entries()) if e.get("kind") == "safe-mode"), None)
    if last is not None:
        answer = owner.read(args, repo.root)
        if (last.get("answer"), last.get("owner")) == (answer.id, answer.words):
            print("Safe mode was ended by this very answer already. Nothing was done.")
            return 0
    raise Attention("veto is not in safe mode, so --said and --item are not needed. Nothing was done.")


# --- uninstall


def _unset_base(repo, newline_added):
    """Remove agent-veto.base, leaving .git/config byte for byte as it was where that can be."""
    path = repo.common / "config"
    failed = "agent-veto.base could not be removed from %s: %s\nveto's record is kept: see to this, then run " \
             "veto uninstall --yes again."
    busy = path.with_name("config.lock")
    if os.path.lexists(busy):
        raise Attention(failed % (path, "%s is there, so another Git command is writing the settings, or one "
                                        "was cut off (then delete that file)." % busy))
    content = path.read_bytes()
    # `git config --unset` keeps the section header when a comment precedes it, so the section that
    # holds nothing else is cut out by hand.
    alone = re.search(rb"^\[agent-veto\]\n\tbase = [^\n]*\n(?=\[|\Z)", content, re.MULTILINE)
    if alone:
        rest = content[:alone.start()] + content[alone.end():]
        if newline_added and alone.end() == len(content) and rest.endswith(b"\n"):
            rest = rest[:-1]
        _write(path, rest)
    done = repo.git("config", "--local", "--unset-all", "agent-veto.base", ok=False)
    if _local_base(repo) is not None:
        raise Attention(failed % (path, done.stderr.strip() or "it is still set."))


def _remove_lines(path, record):
    """Take the lines that init added out of info/exclude, each once."""
    content = _read(path)
    if content is None:
        return
    ends = content.endswith(b"\n")
    lines = content.split(b"\n")[:-1 if ends else None]
    taken = []
    for wanted in map(os.fsencode, record["lines"]):
        for number in reversed(range(len(lines))):
            if number not in taken and lines[number].rstrip(b"\r") == wanted:
                taken.append(number)
                break
    if not taken:
        return
    kept = [line for number, line in enumerate(lines) if number not in taken]
    rest = b"\n".join(kept) + (b"\n" if ends and kept else b"")
    # The newline that was added to the owner's last line goes only if nothing came after ours.
    if record["newline"] and min(taken) == len(kept) and rest.endswith(b"\n"):
        rest = rest[:-1]
    if record["created"] and not rest:
        osutil.unlink(path)
    else:
        _write(path, rest)


def _remove_folders(folders):
    for folder in sorted(map(Path, folders), key=lambda path: len(path.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            osutil.rmdir(folder)


def _removals(repo, state):
    """([(what it does, how)], [what is left for the owner to do]). Changes nothing."""
    data = state.installed() or {}
    recorded = data.get("hooks", {})
    places = {osutil.path_key(place): place for place in door.hook_places(repo)}
    for name in recorded:
        places.setdefault(osutil.path_key(name), Path(name))
    steps, by_hand = [], []
    for place in places.values():
        name = _recorded_as(recorded, place)
        if name is not None:
            place = Path(name)  # as it was written down, so that the earlier hook gets the very same name back
        before = _before(place)
        entry = None if name is None else recorded[name]
        ours = door.is_ours(place)
        # Only what init renamed is the earlier hook: any other file of that name is not veto's to move.
        restore = bool(entry and entry["restore"]) and os.path.lexists(before)
        if ours and not restore and os.path.lexists(before):
            by_hand.append("%s is left where it is: veto did not save it, so it is not made the hook." % before)
        if ours and not door.can_write(repo, place):
            by_hand.append("Remove %s yourself: veto does not write there. Other repositories may use it, "
                           "and without agent-veto.base it does nothing here." % place)
        elif restore and (ours or not os.path.lexists(place)):
            target = place.with_name(entry.get("name") or place.name)
            steps.append(("put the earlier hook back as %s" % target,
                          lambda place=place, before=before, target=target: _restore(before, place, target)))
        elif ours:
            steps.append(("remove the hook %s" % place, lambda place=place: osutil.unlink(place)))
        elif restore:
            by_hand.append("%s is kept as it is: another hook stands at %s now." % (before, place))
    if _local_base(repo) is not None:
        steps.append(("remove git config agent-veto.base",
                      lambda: _unset_base(repo, data.get("config_newline", False))))
    exclude = data.get("exclude")
    if exclude and exclude["lines"]:
        steps.append(("remove from %s the lines: %s" % (_exclude_file(repo), " ".join(exclude["lines"])),
                      lambda: _remove_lines(_exclude_file(repo), exclude)))
    if data.get("folders"):
        steps.append(("remove the folders that were made for it, if empty",
                      lambda: _remove_folders(data["folders"])))
    if state.dir.exists():
        steps.append(("delete %s" % state.dir, state.remove))
    return steps, by_hand


def _not_through_door(repo, state):
    """What to say about commits on the main branch that did not come through the door, or None.

    Only looks. door.settle() would write to the record.
    """
    was = next((e["main"] for e in reversed(state.entries()) if e.get("kind") in ("init", "in")), None)
    if was is None or repo.base is None:
        return None
    now = repo.branch_tip(repo.base)
    if now == was:
        return None
    if now and repo.rev(was) and repo.is_ancestor(was, now):
        if state.approval(was, now) is not None or door._remote_has(repo, now):
            return None
        return ("These commits on %s did not go through the door (nothing is done about them):%s"
                % (repo.base, door._lines(door._listing(repo, was, now))))
    return ("%s did not get to where it is through the door: it stood at %s and is at %s."
            % (repo.base, was[:12], now[:12] if now else "no commit"))


def _tell_what_is_left(repo, state):
    """What was waiting, and what is on main without having come through the door."""
    try:
        waiting, gone = state.still_waiting()
        if waiting:
            print("Handed in and not let in yet (their branches stay as they are):")
            for entry in waiting:
                print("  %s at %s" % (entry["branch"], entry["commit"][:12]))
        _print_gone(gone)
        warning = _not_through_door(repo, state)
        if warning:
            print(warning)
    except Exception:  # whatever is broken there must not keep veto from being removed
        print("veto's queue or record cannot be read, so it cannot say what was still to go in. Uninstalling "
              "goes on.")


def _uninstall(repo, yes):
    state = State(repo)
    steps, by_hand = _removals(repo, state)
    if not steps:
        print("veto is not installed in this repository.")
        return 0
    _tell_what_is_left(repo, state)
    if yes:
        with state.lock(), safe_mode.shut_on_fault(repo, "uninstall"):
            _clear_temporary_files(repo, state)  # first: a folder that holds one is not empty
            steps, by_hand = _removals(repo, state)
            for text, step in steps:
                step()
                print("done: %s" % text)
    else:
        print("Uninstalling would:")
        for text, _ in steps:
            print("  " + text)
    for text in by_hand:
        print(text)
    shared = repo.root / ".shared_agent"
    if shared.is_dir():
        print("%s stays, with the settings, plans and advice. Delete it yourself if you do not want it." % shared)
    print("The three small unused objects of the self-test stay too; Git removes them in time.")
    if not yes:
        print("Nothing was changed. Run veto uninstall --yes to do this.")
    return 0
